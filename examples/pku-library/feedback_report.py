"""Build bounded, review-only improvement reports for the PKU library extension."""

import html
import json
import math
import os
import re
import tempfile
from collections import Counter
from datetime import datetime, timezone
from difflib import SequenceMatcher
from pathlib import Path

from feedback_store import CHANNELS, redact
from search_baseline import CONFIG_PATH, ROOT, load_json, write_json

TARGETS = {
    "标题召回": "search_baseline.py / title_match_details",
    "关键词召回": "search_baseline.py / keyword_evidence",
    "语义召回": "search_baseline.py / search、split_raw_content",
    "截取合并": "search_baseline.py / merge_candidate_results",
    "筛选排序": "rerank_candidates.py / SYSTEM_PROMPT、validate_rerank_response、rerank",
    "页面资料": "页面级content数据.json / pages，核对 content、raw_content、url",
    "时效核验": "live_hours.py / get_live_data、live_answer",
    "回答引用": "answer_generation.py / build_evidence、validate_answer、synthesize",
    "上下文": "conversation.py / resolve_query",
    "接口": "backend_server.py / ApiHandler.handle_stream、extension/background.js / readQueryStream",
    "界面": "extension/content.js / addAnswer、addFeedback，extension/content.css",
    "待核实": "query_mvp.py / run_query，按请求阶段补查",
}
FIELDS = {
    "hypothesis": "可能原因", "evidence": "判断依据", "uncertainty": "不确定性",
    "check": "待补查", "impact": "影响范围", "expected": "预期行为（待核实）",
    "actual": "实际表现", "steps": "建议步骤", "verify": "验证方法",
}
FILES = ("report.json", "report.md", "cases.draft.json")


def sample(number, entry):
    trace = entry.get("diagnostics", {})
    snapshot = {key: trace.get(key) for key in
                ("status", "selected_ids", "citation_ids", "read_status", "answer_status",
                 "fallback_used", "fallback_code") if key in trace}
    snapshot["channels"] = {
        name: [{"page_id": row["page_id"], "rank": row["rank"]}
               for row in trace.get("channels", {}).get(name, [])[:10]]
        for name in CHANNELS
    }
    return dict(number=number, reasons=entry["reasons"], detail=redact(entry.get("detail", ""), 500),
                query=redact(trace.get("query", ""), 300), answer=redact(trace.get("answer", ""), 800),
                version=entry["version"], source_ids=entry["source_ids"], trace=snapshot)


GUIDANCE = {
    "标题召回": ("精确页名可能没有被标题通道收录", "复查规范化后的整标题与模糊命中证据，先修正漏掉的字面变体。", "用原题、同名页及错字对照检查标题前 3 名。"),
    "关键词召回": ("专业术语可能未形成明确字面证据", "比对原文中连续短语和编号，检查关键词证据过滤。", "同时复测完整术语和通用短语，检查无关补入。"),
    "语义召回": ("语义候选可能未覆盖目标服务", "人工标注目标页后检查摘要和最佳原文片段，比较向量前 5 与前 10。", "复测目标页排名、Hit@1 和 MRR@10。"),
    "截取合并": ("候选截取或合并可能遗漏页面", "重放三路完整排名，核对前 5、3、3 截取与按页面编号合并。", "比较合并前后目标页、置顶标识和原排名。"),
    "筛选排序": ("筛选可能误删或降低目标页的位置", "复查候选与已选页面，核对置顶标志、筛选提示和合法返回编号。", "对照筛选前后正确页保留率及首位命中。"),
    "页面资料": ("资料覆盖或网址可能需要更新", "手动核对官方页面、有效范围及摘要，标出缺失段落或错误网址。", "确认链接可访问，原文明确支持关键事实。"),
    "时效核验": ("日期、临时通知或缓存可能影响结果", "核实北京时间、服务范围、通知生效日和缓存时间。", "分别复测工作日、假期及官网读取失败。"),
    "回答引用": ("证据提取、回答或引用可能偏离原文", "比对筛选页与实际引用，逐句核查限定条件和编号。", "验证每个结论有出处，资料不足时明确提示。"),
    "上下文": ("追问补全或任务理解可能有偏差", "用同一问题分别复现独立提问和追问，核查身份条件。", "复测话题切换与代词指代，确认无跨轮污染。"),
    "接口": ("服务异常可能触发回退", "核对安全错误码、上游响应和超时，检查中断时的恢复路径。", "模拟超时及断流，确认重试不重复输出。"),
    "界面": ("插件交互可能影响阅读或操作", "在窄窗及多标签下复现反馈描述，检查对应控件和样式。", "用 Chromium 验证操作路径、焦点和跨页面状态。"),
    "待核实": ("当前信息不足以定位故障", "补录最短复现问题、目标页面及预期行为。", "由维护者复现并标注后再分类。"),
}


class LocalCaseModel:
    """Nearest labelled question using TF-IDF weighted character bigrams."""

    def __init__(self, cases):
        self.cases = cases
        texts = [self.terms(item["query"]) for item in cases]
        frequency = Counter(term for terms in texts for term in terms)
        self.weights = {term: 1 + math.log((1 + len(cases)) / (1 + count))
                        for term, count in frequency.items()}
        self.unknown_weight = 1 + math.log(1 + len(cases))
        self.vectors = [self.vector(terms) for terms in texts]

    @staticmethod
    def terms(text):
        text = re.sub(r"[^\w]", "", text.lower())
        return Counter(text[index:index + 2] for index in range(len(text) - 1))

    def vector(self, terms):
        values = {term: count * self.weights.get(term, self.unknown_weight) for term, count in terms.items()}
        length = math.sqrt(sum(value ** 2 for value in values.values()))
        return {term: value / length for term, value in values.items()}

    def predict(self, query):
        terms = self.terms(query)
        if len(terms) < 3 or not self.cases:
            return None
        vector = self.vector(terms)
        scores = [sum(value * candidate.get(term, 0) for term, value in vector.items())
                  for candidate in self.vectors]
        index = scores.index(max(scores))
        if scores[index] < 0.55:
            return None
        case = self.cases[index]
        return dict(case_id=case["case_id"], similarity=round(scores[index], 3),
                    suggested_page_ids=case["expected_page_ids"])


def title_matches(query, titles):
    normalized = re.sub(r"\s+", "", query).lower()
    hits = [(len(title), page_id) for page_id, title in titles.items()
            if len(title) >= 4 and title in normalized]
    if not hits:
        return []
    longest = max(length for length, page_id in hits)
    return sorted(page_id for length, page_id in hits if length == longest)


def locate(item, matches, title_hit):
    trace = item["trace"]
    reasons = item["reasons"]
    note = item["detail"]
    channels = trace["channels"]
    pool = {row["page_id"] for rows in channels.values() for row in rows}
    selected = trace.get("selected_ids", [])
    cited = trace.get("citation_ids", [])
    if re.search("按钮|壁纸|输入框|字体|弹窗|滚动|界面|排版", note):
        return "界面"
    if trace.get("read_status") in ("partial", "unverified") or "信息已经过时" in reasons:
        return "时效核验"
    if trace.get("fallback_used"):
        return "接口" if "call_failed" in str(trace.get("fallback_code")) else "回答引用"
    if "链接或页面无法访问" in reasons:
        return "页面资料"
    if "没有理解我的问题" in reasons:
        return "上下文"
    if "页面不相关" in reasons:
        if not pool:
            return "待核实"
        if matches:
            if not pool.intersection(matches):
                return "标题召回" if title_hit else "语义召回"
            if not set(selected).intersection(matches) or selected[0] not in matches:
                return "筛选排序"
            if not set(cited).intersection(matches):
                return "回答引用"
        if not channels["keyword"] and re.search(r"[A-Za-z]{2,}|\d{3,}", item["query"]):
            return "关键词召回"
        if not channels["vector"]:
            return "语义召回"
        return "截取合并" if not selected or not set(selected).issubset(pool) else "待核实"
    if "回答不准确" in reasons or "回答不够详细" in reasons:
        return "回答引用"
    return "待核实"


def finding(item, titles):
    matches = title_matches(item["query"], titles)
    similar = item.get("similar_case")
    expected_ids = matches or (similar["suggested_page_ids"] if similar else [])
    stage = locate(item, expected_ids, bool(matches))
    trace = item["trace"]
    hypothesis, steps, verify = GUIDANCE[stage]
    evidence = "用户勾选" + "、".join(item["reasons"])
    if matches:
        evidence += f"，问题包含完整页名，对应编号 {matches}"
    if similar:
        evidence += f"，相似标注题 {similar['case_id']}，字面相似度 {similar['similarity']}，参考页 {similar['suggested_page_ids']}"
    if trace.get("status") == "unavailable":
        evidence += "，缺少当时的检索摘要"
    else:
        evidence += f"，筛选 {trace.get('selected_ids', [])}，引用 {trace.get('citation_ids', [])}"
        if trace.get("fallback_used"):
            evidence += f"，出现回退 {trace.get('fallback_code')}"
        if trace.get("read_status") not in (None, "not_requested"):
            evidence += "，实时核验状态 " + trace["read_status"]
    return dict(cases=[item["number"]], stage=stage, location=TARGETS[stage],
                priority="P2" if stage in ("界面", "待核实") else "P1",
                hypothesis=hypothesis, evidence=evidence,
                uncertainty="仅有用户反馈与有限摘要。页名重合不保证目标正确，未保留全部排名和原始证据。",
                check="请人工确认所需服务及适用条件，补查原页面和完整检索结果。",
                impact=f"样本 {item['number']}，本次展示页面 {item['source_ids']}，总体影响待测",
                expected=(f"核对参考页面 {expected_ids} 是否适用，确认后应能找到并引用。" if expected_ids else
                          "针对用户所选问题提供可验证的结果，具体预期待人工标注。"), actual=item["answer"][:150] or "缺少回答摘要，请复现",
                steps=steps, verify=verify)


def suggest_categories(samples):
    texts = {item["number"]: re.sub(r"[^\w]", "", item["detail"].replace("[已隐藏]", "")).lower()
             for item in samples if "其他" in item["reasons"] and item["detail"]}
    groups = []
    for number, text in texts.items():
        if len(text) < 2:
            continue
        for group in groups:
            match = SequenceMatcher(None, text, group["phrase"]).find_longest_match()
            if match.size >= 4 or (match.size >= 2 and match.size >= min(len(text), len(group["phrase"])) * 0.6):
                group["phrase"] = text[match.a:match.a + match.size]
                group["cases"].append(number)
                break
        else:
            groups.append({"phrase": text, "cases": [number]})
    return [dict(cases=group["cases"], name=group["phrase"][:20],
                 reason="多条“其他”包含此共同表达。请核实含义是否一致，再决定增设或合并类别。")
            for group in groups if len(group["cases"]) >= 2]


def analyze(batch_id, entries, likes):
    config = load_json(CONFIG_PATH)
    titles = {int(page["page_id"]): re.sub(r"\s+", "", page.get("title", "")).lower()
              for page in load_json(ROOT / config["data_file"])["pages"] if page.get("is_active", 1)}
    samples = [sample(number, entry) for number, entry in enumerate(entries, 1)]
    model = LocalCaseModel(load_json(ROOT / "页面检索测试问题集.json"))
    for item in samples:
        item["similar_case"] = model.predict(item["query"])
    findings = sorted((finding(item, titles) for item in samples), key=lambda group: group["priority"])
    return dict(batch_id=batch_id, generated_at=datetime.now(timezone.utc).isoformat(),
                method="local_tfidf_1nn_and_rules_v1", review_required=True, negative_count=len(samples),
                helpful_at_start=likes, reasons=dict(Counter(reason for item in samples for reason in item["reasons"])),
                samples=samples, findings=findings, categories=suggest_categories(samples))


def draft_cases(report):
    drafts = []
    for item in report["samples"]:
        finding = next(group for group in report["findings"] if item["number"] in group["cases"])
        drafts.append(dict(case_id=item["number"], query=item["query"], identity=None, expected_page_ids=[],
                           reference_case=item.get("similar_case"),
                           suggested_behavior=finding["expected"], review_required=True,
                           batch_id=report["batch_id"], stage=finding["stage"]))
    return drafts


def plain(value):
    return re.sub(r"([\\\[\]()!*_#|~])", r"\\\1", html.escape(" ".join(str(value).split())))


def markdown(report):
    title = "图书馆导航反馈分析" + ("（模拟样例）" if report.get("demo") else "")
    method = "本地规则与相似题匹配"
    if report.get("ai_cases"):
        method = "DeepSeek 分析样本 " + "、".join(map(str, report["ai_cases"])) + "，其余使用本地规则"
    if report.get("fallback"):
        method = "DeepSeek 分析未完成，已使用本地规则"
    lines = ["# " + title, "", "批次 " + report["batch_id"], "",
             f"本批有效点踩 {report['negative_count']} 条，启动时有效点赞共 {report['helpful_at_start']} 条。多选原因可重复计数。",
             "、".join(f"{plain(key)} {count} 次" for key, count in report["reasons"].items()), "",
             method + "。下列推测须人工审核，未修改代码、排序或正式评测集。", ""]
    for group in report["findings"]:
        indices = "、".join(map(str, group["cases"]))
        lines.extend([f"## {group['priority']} · {group['stage']} · 样本 {indices}", "",
                      "- 分析来源　" + group.get("method", "本地规则"), "- 建议核对 " + group["location"]])
        lines.extend(f"- {label}　{plain(group[name])}" for name, label in FIELDS.items())
        lines.append("")
    lines.extend(["## “其他”的分类建议", ""])
    if not report["categories"]:
        lines.append("尚无可核实的重复诉求。")
    for group in report["categories"]:
        lines.append(f"- {plain(group['name'])}（样本 {group['cases']}）　{plain(group['reason'])}")
    lines.extend(["", "## 用户反馈与复现证据", "", "排名仅覆盖进入候选池的页面，格式为页面编号／原排名。", ""])
    for item in report["samples"]:
        trace = item["trace"]
        lines.extend([f"### 样本 {item['number']}", "", "- 用户勾选　" + "、".join(map(plain, item["reasons"])),
                      "- 补充说明　" + plain(item["detail"] or "未填写"),
                      "- 复现问题　" + plain(item["query"] or "缺少问题摘要"),
                      "- 回答摘要　" + plain(item["answer"] or "缺少回答摘要")])
        for channel, rows in trace["channels"].items():
            ranks = "、".join(f"{row['page_id']}/{row['rank']}" for row in rows)
            lines.append(f"- {channel}　{ranks or '无记录'}")
        lines.extend([f"- 筛选 {trace.get('selected_ids', '未知')}，引用 {trace.get('citation_ids', '未知')}",
                      f"- 读取 {trace.get('read_status', '未知')}，回退 {trace.get('fallback_used', '未知')}，"
                      f"原因 {trace.get('fallback_code') or '未记录'}", ""])
    lines.extend(["## 审核与回归", "", "核实原网页与适用身份，补全草稿中的正确页面。记录审核人、改动及前后指标，"
                  "分别复测原 48 题和已审新增题。涉及冻结基线时更新版本与文件哈希。"])
    return "\n".join(lines) + "\n"


def directory(root, batch_id):
    if not re.fullmatch("[a-f0-9]{32}", batch_id):
        raise ValueError("批次编号无效")
    path = Path(root) / batch_id
    if path.is_symlink() or path.resolve().parent != Path(root).resolve():
        raise ValueError("报告路径无效")
    return path


def report_complete(root, batch_id):
    path = directory(root, batch_id)
    return all((path / filename).is_file() for filename in FILES)


def remove_report(root, batch_id):
    path = directory(root, batch_id)
    if path.is_dir():
        for filename in FILES:
            (path / filename).unlink(missing_ok=True)
        if not any(path.iterdir()):
            path.rmdir()


def publish(root, report):
    root.mkdir(parents=True, exist_ok=True)
    target = directory(root, report["batch_id"])
    with tempfile.TemporaryDirectory(dir=root) as staging:
        folder = Path(staging)
        write_json(folder / FILES[0], report)
        (folder / FILES[1]).write_text(markdown(report), encoding="utf-8")
        write_json(folder / FILES[2], draft_cases(report))
        os.replace(folder, target)
