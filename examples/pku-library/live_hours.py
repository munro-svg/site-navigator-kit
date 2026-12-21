from __future__ import annotations

import html
import re
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from http.client import HTTPException
from threading import Lock
from urllib.parse import urljoin


BEIJING = timezone(timedelta(hours=8))
HOURS = "https://www.lib.pku.edu.cn/3wxbz/32fwsjyfwfb/index.htm"
NOTICES = "https://www.lib.pku.edu.cn/2xxzzfw/26xwgg/262gglb/index.htm"
DETAIL = re.compile(re.escape(NOTICES.rsplit("/", 1)[0]) + r"/[a-f0-9]{32}\.htm")
TIMEOUT = 6
WORKERS = ThreadPoolExecutor(max_workers=4, thread_name_prefix="public-hours")


class ReadError(Exception):
    pass


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ReadError("redirect")


def download(url: str) -> str:
    if url not in (HOURS, NOTICES) and not DETAIL.fullmatch(url):
        raise ReadError("unregistered")
    try:
        opener = urllib.request.build_opener(NoRedirect())
        with opener.open(url, timeout=TIMEOUT) as response:
            if response.geturl() != url or response.headers.get_content_type() != "text/html":
                raise ReadError("unexpected_response")
            body = response.read(2_000_001)
            if len(body) > 2_000_000:
                raise ReadError("too_large")
            text = body.decode("utf-8")
    except urllib.error.HTTPError as error:
        raise ReadError("access" if error.code in (401, 403) else "http_error") from error
    except (OSError, UnicodeError, HTTPException) as error:
        reason = getattr(error, "reason", error)
        raise ReadError("timeout" if isinstance(reason, TimeoutError) else "network") from error
    if re.search(r"<title>[^<]*(登录|认证)|仅限校园网", text):
        raise ReadError("access")
    return re.sub(r"<!--.*?-->|<(script|style)\b[^>]*>.*?</\1>", "", text, flags=re.I | re.S)


def plain(markup: str) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]*>", " ", markup)).split())


@dataclass(frozen=True)
class Room:
    area: str
    name: str
    location: str
    hours: str


def read_rooms(markup: str) -> list[Room]:
    rooms = []
    for area, table in re.findall(r'scroll_title[^>]*>(东区|西区)</div>.*?<table\b[^>]*>(.*?)</table>', markup, re.S):
        last = None
        for row in re.findall(r"<tr\b[^>]*>(.*?)</tr>", table, re.S):
            cells = [plain(cell) for cell in re.findall(r"<td\b[^>]*>(.*?)</td>", row, re.S)]
            if len(cells) < 4:
                continue
            name, location, description, hours = cells[-4:]
            if not name and not location and last:
                name, location = last
            elif name and location:
                last = (name, location)
            service = re.match(r"(还书处|闭架借书处|预约取书处|取书处|办证处|证卡处)[：:]", description)
            if service and service[1] not in name:
                name += " " + service[1]
            if name and location and re.search(r"\d{1,2}[:：]\d{2}", hours):
                rooms.append(Room(area, name, location, hours))
    if not rooms:
        raise ReadError("schedule_layout")
    return rooms


@dataclass(frozen=True)
class Notice:
    published: date
    title: str
    url: str


def read_notices(markup: str) -> list[Notice]:
    items = re.findall(r'<a class="item" href="([^"]+)">\s*<div class="time[^"]*">(\d{4}-\d\d-\d\d)</div>'
                       r'\s*<div class="title[^"]*">(.*?)</div>', markup, re.S)
    if not items:
        raise ReadError("list_layout")
    notices = []
    for path, stamp, title in items:
        title = plain(title)
        if not re.search(r"开放|闭馆|开馆|服务时间|暂停服务|开闭馆|服务安排|临时关闭|暂停开放", title):
            continue
        url = urljoin(NOTICES, path)
        if not DETAIL.fullmatch(url):
            raise ReadError("unregistered")
        try:
            notices.append(Notice(date.fromisoformat(stamp), title, url))
        except ValueError as error:
            raise ReadError("invalid_date") from error
    return notices


def read_article(markup: str) -> str:
    article = re.search(r'<div class="article preset_style_article[^"]*">(.*?)</div>', markup, re.S)
    if not article:
        raise ReadError("article_layout")
    content = re.sub(r"</(?:tr|p|h[1-6])>", "\n", re.sub(r"[\r\n]+", " ", article[1]))
    lines = [plain(line) for line in content.splitlines()]
    body = "\n".join(line for line in lines if line)
    if not body or len(body) > 5000 or not re.search(r"\d{1,2}[:：]\d\d|闭馆|暂停|关闭", body):
        raise ReadError("article_fields")
    return body


@dataclass(frozen=True)
class Snapshot:
    data: list[Room] | list[Notice] | str
    fetched_at: str
    expires: float


class SourceCache:
    def __init__(self):
        self.cache = {}
        self.inflight = {}
        self.lock = Lock()

    def load(self, url: str) -> Snapshot:
        parser, ttl = {HOURS: (read_rooms, 600), NOTICES: (read_notices, 180)}.get(url, (read_article, 300))
        data = parser(download(url))
        return Snapshot(data, datetime.now(BEIJING).isoformat(timespec="seconds"), time.monotonic() + ttl)

    def begin(self, url: str):
        with self.lock:
            now = time.monotonic()
            self.cache = {key: item for key, item in self.cache.items() if item.expires > now}
            if url in self.cache:
                return self.cache[url]
            future = self.inflight.get(url)
            if future is None:
                future = WORKERS.submit(self.load, url)
                self.inflight[url] = future
            return future

    def get(self, url: str) -> tuple[Snapshot, bool]:
        future = self.begin(url)
        if isinstance(future, Snapshot):
            return future, True
        try:
            snapshot = future.result(timeout=TIMEOUT + 1)
            if snapshot.expires <= time.monotonic():
                raise ReadError("expired")
            with self.lock:
                self.cache[url] = snapshot
            return snapshot, False
        except TimeoutError as error:
            raise ReadError("timeout") from error
        finally:
            if future.done():
                with self.lock:
                    if self.inflight.get(url) is future:
                        self.inflight.pop(url)


CACHE = SourceCache()


DAY = timedelta(days=1)
DATE = re.compile(r"(?:(\d{4})年)?(\d{1,2})月(\d{1,2})[日号]?")
PERIOD = re.compile(
    r"(?:(\d{4})年)?(\d{1,2})月(\d{1,2})[日号]?(?:[（(][^）)]{1,8}[）)])?"
    r"(?:(?:至|到|[-—~～]+)(?:(\d{4})年)?(?:(\d{1,2})月)?(\d{1,2})[日号]?)?"
)


def requested_range(query: str, today: date) -> tuple[date, date]:
    text = re.sub(r"\s+", "", query)
    text = re.sub(r"(\d{4})-(\d{1,2})-(\d{1,2})", r"\1年\2月\3日", text)
    if DATE.search(text):
        return next(periods(text, today))
    monday = today - DAY * today.weekday()
    offset = 7 if "下周" in text else -7 if "上周" in text else 0
    weekday = re.search(r"(?:周|星期)([一二三四五六日天末])", text)
    if weekday:
        label = weekday[1].replace("天", "日")
        if label == "末":
            return monday + DAY * (offset + 5), monday + DAY * (offset + 6)
        start = monday + DAY * (offset + "一二三四五六日".index(label))
        if not re.search(r"[本这上下]周", text) and start < today:
            start += 7 * DAY
        return start, start
    if re.search(r"[本这上下]周", text):
        return monday + DAY * offset, monday + DAY * (offset + 6)
    for word, delta in (("明天", 1), ("明日", 1), ("后天", 2), ("昨天", -1)):
        if word in text:
            return today + DAY * delta, today + DAY * delta
    if re.search(r"国庆|春节|元旦|寒假|暑假|中秋|端午|五一|假期|节假日|清明", text):
        raise ReadError("need_date")
    return today, today


def periods(text: str, base: date):
    for match in PERIOD.finditer(re.sub(r"\s+", "", text)):
        year, month, day, end_year, end_month, end_day = match.groups()
        start_year = int(year or base.year)
        if not year and base.month == 12 and int(month) == 1:
            start_year += 1
        start = date(start_year, int(month), int(day))
        finish_month = int(end_month or start.month)
        finish_year = int(end_year or start.year + (finish_month < start.month))
        finish = date(finish_year, finish_month, int(end_day or start.day))
        if finish < start:
            raise ReadError("invalid_date")
        yield start, finish


def relevant_notice(body: str, notice: Notice, start: date, end: date) -> bool:
    lines = [line for line in body.splitlines() if not re.fullmatch(
        r"(?:北京大学图书馆)?\s*\d{4}\s*年\s*\d{1,2}\s*月\s*\d{1,2}\s*日\s*", line)]
    if "延长" in notice.title:
        lines = [re.sub(r"自?\s*(?:\d{4}年)?\s*\d{1,2}\s*月\s*\d{1,2}\s*日(?:起)?.{0,12}?恢复(?:正常|常规|原有)开放时间", "", line)
                 for line in lines]
    try:
        ranges = list(periods("\n".join(lines), notice.published))
    except ValueError as error:
        raise ReadError("invalid_date") from error
    if not ranges:
        raise ReadError("undated_notice")
    return any(left <= end and right >= start for left, right in ranges)



TIME_INTENT = re.compile(r"开馆|闭馆|开门|关门|开放时间|服务时间|营业时间|几点开|几点关|"
                         r"几点.*(?:开放|结束|下班|上班)|延长开放|开放吗|开不开|开到几点|什么时候开|开放到|是否开放|还开吗|延长.*开放|临时关闭")
ROOM_WORDS = re.compile(r"图书馆|总馆|阅览|借还|还书|闭架|证卡|服务台|自习|通识|展厅|大厅|开馆|闭馆")
OUTSIDE = re.compile(r"医学|分馆|新燕园|沙特|深圳|校区|校外访问|数据库|讲座|展览|活动日历|研讨间预约")


def needs_hours(query: str) -> bool:
    if OUTSIDE.search(query):
        return False
    if re.search(r"对.*开放|校外.*开放|向.*开放|预约.*开放|开放获取", query) and not re.search(r"几点|时间|闭馆", query):
        return False
    return bool(TIME_INTENT.search(query) and (ROOM_WORDS.search(query) or
                re.search(r"几点[开关]门|什么时候[开关]门|开放时间|服务时间", query)))


def matching_rooms(rooms: list[Room], query: str) -> list[Room]:
    area = next((value for value in ("东区", "西区") if value in query), "")
    candidates = [room for room in rooms if not area or room.area == area]
    query = query.replace("证卡服务处", "证卡处")
    matches = []
    for room in candidates:
        names = room.name.split()
        if any(name in query for name in names) or room.location in query:
            matches.append(room)
    if matches:
        return matches
    keywords = re.findall(r"[\u4e00-\u9fff]{2,}", query)
    for room in candidates:
        if any(room.name[:4] in word for word in keywords if len(room.name) >= 4):
            matches.append(room)
    return matches


def applies_to_room(body: str, room: Room) -> bool:
    name = room.name.split()[-1]
    compact = re.sub(r"\s+", "", body)
    return name in compact or name.replace("阅览厅", "厅") in compact


CLOCK_RANGE = re.compile(r"(?<!\d)(?:[01]?\d|2[0-3])[:：][0-5]\d\s*[-—至–~～]+\s*"
                         r"(?:(?:[01]?\d|2[0-3])[:：][0-5]\d|24[:：]00)(?!\d)")


def extension_summary(body: str, notice: Notice, start: date, end: date, selected: list[Room]) -> str:
    if "延长" not in notice.title or re.search(r"闭馆|暂停|关闭|除外|另行|不含", body):
        return ""
    groups = {}
    names = []
    active = False
    for line in body.splitlines():
        compact = re.sub(r"\s+", "", line)
        if DATE.search(compact):
            names.clear()
            ranges = list(periods(compact, notice.published))
            active = len(ranges) == 1 and ranges[0][0] <= start <= end <= ranges[0][1]
            compact = PERIOD.sub("", compact)
        if not active:
            continue
        if re.fullmatch(r"(?:东区|西区)[\u4e00-\u9fff\d（）()、]{1,36}(?:厅|室|区)", compact):
            names.append(compact)
            continue
        if names and CLOCK_RANGE.fullmatch(compact):
            matched = [name for name in names if not selected or any(applies_to_room(name, room) for room in selected)]
            if matched:
                groups.setdefault(compact, []).extend(matched)
        names.clear()
    if not groups:
        return ""
    if selected and len(selected) == 1 and len(groups) == 1:
        return f"{selected[0].area}{selected[0].name}临时开放时间为 {next(iter(groups))}。"
    return "\n".join(f"临时开放时间为 {hours}，适用于{'、'.join(dict.fromkeys(areas))}。"
                     for hours, areas in groups.items())


def regular_overview(rooms: list[Room], query: str, adjusted: bool) -> str:
    area = next((name for name in ("东区", "西区") if name in query), "")
    groups = {}
    for room in rooms:
        if area and room.area != area:
            continue
        name = room.name.split()[-1]
        if name not in ("综合服务台", "闭架借书处", "还书处"):
            if adjusted or name not in ("自然科学阅览厅", "社会科学阅览厅", "通识参阅厅"):
                continue
        hours = room.hours.removeprefix("周一至周日").strip()
        if hours == room.hours or not CLOCK_RANGE.fullmatch(hours):
            continue
        groups.setdefault(hours, []).append(room.area + name)
    if not groups:
        return ""
    lines = [f"{'、'.join(dict.fromkeys(names))} {hours}" for hours, names in groups.items()]
    return "部分服务点常规开放时间（各区域不同）\n" + "\n".join(lines)


def notice_summary(body: str, notice: Notice, selected: list[Room], start: date, end: date) -> str:
    summary = extension_summary(body, notice, start, end, selected)
    if summary:
        return summary
    spans = list(periods(body, notice.published))
    times = set(re.findall(r"\d{1,2}[:：]\d{2}\s*[-—至–]\s*\d{1,2}[:：]\d{2}", body))
    if (len(times) == 1 and len(selected) == 1 and "延长" in notice.title
            and applies_to_room(body, selected[0]) and "闭馆" not in body
            and len(spans) == 1 and spans[0][0] <= start <= end <= spans[0][1]):
        return f"{selected[0].area}{selected[0].name}临时开放时间为 {next(iter(times))}。"
    if len(body) <= 180:
        return body
    return f"请核对《{notice.title}》中对应日期与服务区域的安排。"


def supersedes_schedule(body: str, notice: Notice, start: date, end: date, selected: list[Room]) -> bool:
    ranges = list(periods(body, notice.published))
    if not any(left <= start and right >= end for left, right in ranges):
        return False
    if re.search(r"(?:全馆|全校|总馆|图书馆)(?:全天|临时)?闭馆", body) and len(ranges) == 1:
        return True
    return bool(selected and all(applies_to_room(body, room) for room in selected)
                and re.search(r"延长|调整|暂停|闭馆|关闭", body))


def get_live_data(query: str, today: date, audit: dict) -> list[tuple[str, int, str, str]]:
    def read(url):
        snapshot, cached = CACHE.get(url)
        audit["reads"].append({"url": url, "fetched_at": snapshot.fetched_at, "cached": cached})
        return snapshot.data

    try:
        start, end = requested_range(query, today)
    except (ValueError, StopIteration) as error:
        raise ReadError("invalid_date") from error
    audit.update(start=start.isoformat(), end=end.isoformat())
    CACHE.begin(HOURS)
    notices = read(NOTICES)
    rooms = read(HOURS)
    selected = matching_rooms(rooms, query)
    applicable = []
    recent = [notice for notice in notices if start - 90 * DAY <= notice.published <= min(today, end)]
    for notice in recent:
        CACHE.begin(notice.url)
    for notice in recent:
        body = read(notice.url)
        if not relevant_notice(body, notice, start, end):
            continue
        if selected and "部分阅览" in notice.title and all(
            "阅览" not in room.name and "参阅" not in room.name for room in selected
        ):
            continue
        applicable.append((notice, body))
    audit["matched_rooms"] = len(selected)
    audit["notice_count"] = len(applicable)
    label = start.isoformat() if start == end else f"{start} 至 {end}"
    if start == end:
        label += "（周" + "一二三四五六日"[start.weekday()] + "）"
    sections = []
    for notice, body in applicable:
        summary = notice_summary(body, notice, selected, start, end)
        sections.append((summary, 8, notice.title, notice.url))

    overridden = any(supersedes_schedule(body, notice, start, end, selected)
                     for notice, body in applicable)
    if overridden:
        regular = "该时段以临时通知为准。其他区域和日期请查看常规服务时间。"
    elif selected:
        lines = [f"{room.area} · {room.name}（{room.location}）\n{room.hours}" for room in selected]
        regular = "官网常规服务时间\n" + "\n".join(dict.fromkeys(lines))
        if start == end and start.weekday() >= 5 and all(room.hours.startswith("周一至周五") for room in selected):
            regular = "查询日为周末，未列入该服务点的常规服务日。\n" + regular
    else:
        audit["status"] = "partial"
        regular = ""
        if not applicable or all("部分阅览" in notice.title and "延长" in notice.title for notice, body in applicable):
            regular = regular_overview(rooms, query, bool(applicable))
        if not regular:
            regular = "各区域开放时间不同，请核对具体阅览室或服务台的安排。"
    if len(applicable) > 1:
        audit["status"] = "partial"
        regular += "\n有多则适用通知，若时段冲突，请向馆方核实。"
    elif applicable and not overridden:
        audit["status"] = "partial"
        regular += "\n通知所列时段和区域以临时安排为准。"
    elif not applicable:
        regular += "\n本次核对的最新公告中未找到该日期的适用调整，出发前请留意临时通知。"
    sections.append((regular, 14, "服务时间与空间布局", HOURS))
    if not applicable:
        sections.append(("查看近期开放调整", 8, "公告", NOTICES))
    first, page_id, title, url = sections[0]
    sections[0] = (f"北京时间 {label}\n{first}", page_id, title, url)
    return sections


def live_answer(query: str, today: date | None = None) -> dict:
    audit = {"status": "verified", "reads": []}
    try:
        sections = get_live_data(query, today or datetime.now(BEIJING).date(), audit)
    except ReadError as error:
        audit.update(status="unverified", reason=str(error))
        message = {
            "invalid_date": "请补充有效的具体日期。",
            "need_date": "请补充要查询的具体日期。",
            "access": "页面需要访问权限。",
            "timeout": "官网响应超时。",
        }.get(str(error), "官网时间表或临时安排暂时无法完整读取。")
        sections = [(message + "当前开放安排尚未核实，请查看官网时间表。", 14, "服务时间与空间布局", HOURS),
                    ("出发前请核对最新公告。", 8, "公告", NOTICES)]

    sources = {}
    blocks = []
    results = []
    for text, page_id, title, url in sections:
        if url not in sources:
            source = dict(number=len(sources) + 1, page_id=page_id, title=title, url=url)
            sources[url] = source
            results.append(dict(page_id=page_id, title=title, url=url, answer_mode="page_guidance",
                                is_exact_title_pinned=False, response_text=text, content=text))
        blocks.append({"text": text, "citations": [sources[url]["number"]]})
    return dict(answer_status="answered", live=audit, sources=list(sources.values()), paragraphs=blocks,
                answer="\n\n".join(f"{block['text']}[{block['citations'][0]}]" for block in blocks),
                results=results, rerank_reasons=[], fallback_used=False, fallback_reason=None)
