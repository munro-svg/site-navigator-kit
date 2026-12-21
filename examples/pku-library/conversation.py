from __future__ import annotations

import re
from dataclasses import dataclass


HISTORY_LIMIT = 5
MAX_QUERY_CHARS = 500
MAX_IDENTITY_CHARS = 50
MAX_ANSWER_CHARS = 320

ROLE = re.compile(
    r"(?<!不)(?:如果|假如|换成|换作|作为|对于|我是|是|那|^)(?:我|他|她)?是?(?:一名|一个)?"
    r"(?:北大|北京大学)?(博士后|博士研究生|硕士研究生|研究生|本科生|学生|校友|"
    r"校外读者|校外人员|教师|老师|教职工|访客|机构用户)"
)
FOLLOW_UP = re.compile(
    r"^(?:那|这里|这个|那个|这样|这些|那些|上面|上述|刚才|前面|其中|它|这项|该项|"
    r"最多|最少|可以吗|怎么弄|怎么操作|有啥条件|要什么材料|能借吗|还有吗|具体呢|为什么|怎么办|怎么申请|在哪里|在哪儿|"
    r"多少钱|多久|几点|需要什么|需要哪些|有什么要求|能不能|是否可以|要带|要准备|如果|假如)"
    r"|(?:几本|多少本|借多久|借几天|多少天|在哪办|能办吗|要收费吗|呢)$"
)
TOPIC = re.compile(
    r"活动|讲座|展览|通知公告|开馆|闭馆|开放时间|查新|查收查引|论文|出站报告|"
    r"捐赠|捐书|捐款|分馆|座位|研讨间|研修|数据库|校外访问|馆际互借|文献传递|"
    r"入馆|办证|借书证|借书|借阅|还书|续借|预约|馆藏|古籍"
)
REFERENCE = re.compile(r"第([一二三四五1-5])个")
TIME = re.compile(r"今天|明天|后天|昨天|(?:这|本|下|上)?(?:周|星期)[一二三四五六日天末]?")
BORROWING = re.compile(r"借书(?!证)|借阅|借几本|借多少本|借多久|借几天")


@dataclass(frozen=True)
class Resolution:
    query: str
    identity: str | None
    follow_up: bool = False
    clarification: str = ""


def validate_history(history: list) -> list[dict]:
    if not isinstance(history, list):
        raise ValueError("history 必须是数组")
    turns = []
    seen = set()
    for turn in reversed(history):
        if not isinstance(turn, dict):
            raise ValueError("历史轮次必须是对象")
        if turn.get("status", "completed") != "completed":
            continue
        request_id = turn.get("request_id")
        if not isinstance(request_id, str) or not request_id.strip() or len(request_id) > 80:
            raise ValueError("历史轮次缺少有效 request_id")
        if request_id in seen:
            continue
        query, answer = turn.get("query"), turn.get("answer")
        if not isinstance(query, str) or not query.strip() or len(query) > MAX_QUERY_CHARS:
            raise ValueError("历史问题无效")
        if not isinstance(answer, str) or not answer.strip():
            raise ValueError("历史回答无效")
        identity = turn.get("identity")
        if identity is not None and (not isinstance(identity, str) or len(identity) > MAX_IDENTITY_CHARS):
            raise ValueError("历史身份无效")
        titles = turn.get("titles", [])
        if not isinstance(titles, list) or len(titles) > 5 or any(
            not isinstance(title, str) or not title.strip() or len(title) > 80 for title in titles
        ):
            raise ValueError("历史页面名称无效")
        turns.append(dict(query=query.strip(), answer=answer.strip()[:MAX_ANSWER_CHARS],
                          identity=identity, titles=titles))
        seen.add(request_id)
        if len(turns) == HISTORY_LIMIT:
            break
    return list(reversed(turns))


def is_follow_up(text: str) -> bool:
    text = re.sub(r"^(?:请问|你好|麻烦问一下)[，, ]*", "", text).rstrip("？?。！! ")
    if REFERENCE.search(text) or re.search(r"上述|这项|该项|这本还能|那本还能", text):
        return True
    if re.fullmatch(r"(?:那|还能|能|可以)?(?:续借|预约|还书)(?:呢|吗|可以吗)", text):
        return True
    if TOPIC.search(text):
        return False
    if ROLE.fullmatch(text) or re.fullmatch(r"(?:今天|明天|周末|下周)(?:可以吗|行吗)", text):
        return True
    return bool(FOLLOW_UP.search(text))


def explicit_role(text: str) -> str | None:
    matches = ROLE.findall(text)
    return matches[-1] if matches else None


def resolve_query(query: str, identity: str | None, history: list[dict]) -> Resolution:
    role = explicit_role(query)
    if not is_follow_up(query):
        return Resolution(query, role or identity)
    if not history:
        if BORROWING.search(query):
            return Resolution(query, role or identity)
        return Resolution(query, role or identity, clarification="你想了解哪项图书馆服务？请补充服务或页面名称。")

    start = len(history) - 1
    while start > 0 and is_follow_up(history[start]["query"]):
        start -= 1
    thread = history[start:]
    if BORROWING.search(query) and not any(BORROWING.search(turn["query"]) for turn in thread):
        return Resolution(query, role or identity)
    last = thread[-1]
    effective = identity
    for turn in reversed(thread):
        if turn["identity"] != identity:
            break
        prior_role = explicit_role(turn["query"])
        if prior_role:
            effective = prior_role
            break

    reference = REFERENCE.search(query)
    if reference:
        number = reference.group(1)
        index = int(number) - 1 if number.isdigit() else "一二三四五".index(number)
        if index >= len(last["titles"]):
            return Resolution(query, role or effective, clarification="请告诉我你指的是哪个页面或服务。")
        subject = last["titles"][index]
    else:
        anchor = thread[0]
        subject = anchor["query"]
        if is_follow_up(subject):
            subject = anchor["titles"][0] if anchor["titles"] else anchor["answer"].splitlines()[0]
        subject = ROLE.sub("", subject).strip("，,。？? ")
        if not subject:
            return Resolution(query, role or effective, clarification="请补充具体想咨询的业务名称。")
        parts = [subject]
        for turn in thread[1:]:
            detail = turn["query"]
            if REFERENCE.search(detail) and turn["titles"]:
                parts = [turn["titles"][0]]
            else:
                detail = ROLE.sub("", detail).strip("那呢，,。？? ")
                if detail:
                    parts.append(detail)
        if TIME.search(query):
            parts = [TIME.sub("", part).strip("，,。？? ") for part in parts]
        subject = "，".join(part for part in parts if part)
        if not subject:
            return Resolution(query, role or effective, clarification="请补充具体想咨询的业务名称。")
    prefix = f"{effective}，" if not role and effective and ROLE.fullmatch(effective) else ""
    return Resolution(f"{prefix}{subject}，{query}", role or effective, follow_up=True)
