"""Produce a synthetic report without reading or modifying the feedback database."""

from feedback_report import analyze, draft_cases, markdown
from search_baseline import ROOT, write_json


def demo(deepseek=False):
    samples = [
        ("科技查新怎么办理？", "页面不相关", "", "请查看馆际互借。", 46),
        ("今天几点闭馆？", "信息已经过时", "", "当日安排未核实。", 14),
        ("借书需要什么证件？", "回答不够详细", "", "请看借阅制度。", 64),
        ("校友怎么申请入馆？", "链接或页面无法访问", "", "请看校友服务。", 75),
        ("如何提交出站报告？", "没有理解我的问题", "", "可查询博士后报告。", 39),
        ("查找文献原文", "回答不准确", "", "仅返回了基础检索结果。", 46),
        ("如何续借？", "其他", "希望增大按钮尺寸", "请看书刊借阅。", 64),
        ("怎么借书？", "其他", "按钮尺寸太小", "请看书刊借阅。", 64),
    ]
    entries = []
    for number, (query, reason, detail, answer, page) in enumerate(samples, 1):
        trace = dict(query=query, answer=answer, selected_ids=[page], citation_ids=[page],
                     channels={"vector": [{"page_id": page, "rank": 1}]},
                     read_status="unverified" if number == 2 else "not_requested", fallback_used=number == 6)
        if number == 1:
            trace["channels"]["title"] = [{"page_id": 4, "rank": 2}]
        if number == 6:
            trace["fallback_code"] = "answer_call_failed"
        entries.append(dict(reasons=[reason], detail=detail, version="demo", source_ids=[page], diagnostics=trace))
    if deepseek:
        from feedback_deepseek import analyze_feedback
        for entry in entries:
            entry.update(deepseek_consent=True, feedback_type="not_helpful")
        report = analyze_feedback("demo", entries, 3)
    else:
        report = analyze("demo", entries, 3)
    report["demo"] = True
    folder = ROOT / ("feedback_demo_ai" if deepseek else "feedback_demo")
    folder.mkdir(exist_ok=True)
    write_json(folder / "report.json", report)
    write_json(folder / "cases.draft.json", draft_cases(report))
    (folder / "report.md").write_text(markdown(report), encoding="utf-8")


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--deepseek", action="store_true", help="使用模拟样本验证 DeepSeek 接口")
    demo(parser.parse_args().deepseek)
