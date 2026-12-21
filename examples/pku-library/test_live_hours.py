import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from threading import Event
from unittest.mock import patch

import live_hours as hours
from query_mvp import run_query


TODAY = date(2026, 12, 30)
TABLE = """<div class="scroll_title">东区</div><table><tr>
<td>一层</td><td>证卡处</td><td>东门口</td><td>服务</td>
<td>周一至周五 8:00-11:30 13:00-17:00</td></tr>
<tr><td>自然科学阅览厅</td><td>东区二层</td><td>阅览</td>
<td>周一至周日 6:30-22:30</td></tr></table>"""
LIST = """<a class="item" href="aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa.htm">
<div class="time fs14">2026-12-28</div><div class="title fs18">图书馆闭馆通知</div></a>"""
DETAIL = hours.NOTICES.replace("index.htm", "a" * 32 + ".htm")


class HoursTests(unittest.TestCase):
    def setUp(self):
        self.pages = {hours.HOURS: TABLE, hours.NOTICES: LIST,
                      DETAIL: '<div class="article preset_style_article fs16">2026年12月30日至1月2日全馆闭馆。</div>'}
        self.cache = hours.SourceCache()
        self.enterContext(patch.object(hours, "CACHE", self.cache))
        self.download = self.enterContext(patch.object(hours, "download", side_effect=self.pages.__getitem__))

    def test_dates(self):
        self.assertEqual(hours.requested_range("本周", TODAY), (date(2026, 12, 28), date(2027, 1, 3)))
        self.assertEqual(hours.requested_range("1月1日", TODAY)[0], date(2027, 1, 1))
        self.assertEqual(hours.requested_range("明天", TODAY)[0], date(2026, 12, 31))
        self.assertEqual(hours.requested_range("12月31日-1月2日", TODAY)[1], date(2027, 1, 2))
        self.assertEqual(hours.live_answer("2月30日开馆吗", TODAY)["live"]["status"], "unverified")

    def test_closed_takes_priority(self):
        result = hours.live_answer("今天证卡处几点开放", TODAY)
        self.assertIn("全馆闭馆", result["paragraphs"][0]["text"])
        self.assertNotIn("8:00-11:30", result["answer"])
        self.assertEqual(result["sources"][0]["url"], DETAIL)
        self.assertEqual(result["live"]["status"], "verified")

    def test_normal_and_cache(self):
        result = hours.live_answer("1月5日证卡服务处开放时间", TODAY)
        self.assertIn("8:00-11:30 13:00-17:00", result["answer"])
        self.assertNotIn("全馆闭馆", result["answer"])
        self.assertNotIn("22:30", result["answer"])
        again = hours.live_answer("1月5日自然科学阅览厅几点开", TODAY)
        self.assertIn("22:30", again["answer"])
        self.assertTrue(all(entry["cached"] for entry in again["live"]["reads"]))

    def test_extension_is_limited_to_the_listed_room(self):
        self.pages[hours.NOTICES] = LIST.replace("图书馆闭馆通知", "延长部分阅览区域开放时间")
        self.pages[DETAIL] = ('<div class="article preset_style_article fs16">'
                              '12月29日至1月3日延长部分阅览区域开放时间。东区二层自然科学厅 6:30-24:00</div>')
        room = hours.live_answer("明天自然科学阅览厅几点关门？", TODAY)
        self.assertIn("自然科学阅览厅临时开放时间为 6:30-24:00", room["answer"])
        self.assertNotIn("22:30", room["answer"])
        desk = hours.live_answer("周末证卡处开放时间", TODAY)
        self.assertNotIn("24:00", desk["answer"])
        general = hours.live_answer("今天图书馆几点闭馆", TODAY)
        self.assertEqual(general["live"]["status"], "partial")

    def test_general_question_shows_real_extension_and_separate_service_hours(self):
        self.pages[hours.NOTICES] = LIST.replace("图书馆闭馆通知", "关于延长部分阅览区域开放时间的通知")
        self.pages[hours.HOURS] = TABLE.replace("</table>", "<tr><td>综合服务台</td><td>门厅</td>"
                                                "<td>咨询</td><td>周一至周日 8:00-22:00</td></tr></table>")
        lines = ["为方便读者准备期末考试，图书馆2026年12月29日-2027年1月8日延长部分阅览区开放时间。具体安排如下：",
                 "日期", "开放区域", "开放时间", "12 月29日-1月8日", "西区通识参阅厅", "6:30-24:00",
                 "东区二层自然科学厅", "东区三层社会科学厅", "6:30-24:00", "西区人文学科阅览室",
                 "6:30-24:00", "自1月9日起，上述区域恢复正常开放时间。"]
        self.pages[DETAIL] = '<div class="article preset_style_article">' + "".join(
            f"<p>{line}</p>" for line in lines) + "</div>"
        result = hours.live_answer("你好明天图书馆开放时间是？", TODAY)
        self.assertIn("6:30-24:00", result["paragraphs"][0]["text"])
        self.assertIn("东区二层自然科学厅", result["answer"])
        self.assertIn("西区人文学科阅览室", result["answer"])
        self.assertIn("综合服务台 8:00-22:00", result["answer"])
        self.assertNotIn("22:30", result["answer"])
        self.assertEqual(result["sources"][0]["url"], DETAIL)
        self.assertEqual(result["sources"][1]["url"], hours.HOURS)
        restored = hours.live_answer("1月9日图书馆几点开门", TODAY)
        self.assertNotIn("24:00", restored["answer"])
        self.assertIn("自然科学阅览厅 6:30-22:30", restored["answer"])

    def test_different_dates_do_not_share_times(self):
        notice = hours.Notice(TODAY, "延长开放时间", DETAIL)
        body = "12月30日\n西区通识参阅厅\n6:30-23:00\n12月31日\n东区自然科学厅\n6:30-24:00"
        summary = hours.notice_summary(body, notice, [], TODAY, TODAY)
        self.assertIn("西区通识参阅厅", summary)
        self.assertNotIn("24:00", summary)

    def test_weekend_and_unrelated_queries(self):
        self.assertIn("未列入", hours.live_answer("1月3日证卡处上班吗", TODAY)["answer"])
        self.assertFalse(hours.needs_hours("图书馆对校外读者开放吗"))

    def test_refresh_timeout_never_serves_stale(self):
        with patch("live_hours.time.monotonic", return_value=0):
            hours.live_answer("证卡处开放时间", TODAY)
        self.download.side_effect = hours.ReadError("timeout")
        with patch("live_hours.time.monotonic", return_value=660):
            result = hours.live_answer("证卡处开放时间", TODAY)
        self.assertEqual(result["live"]["reason"], "timeout")
        self.assertIn("尚未核实", result["answer"])
        self.assertNotIn("8:00", result["answer"])

    def test_layout_and_access_errors(self):
        for url in self.pages:
            with self.subTest(url=url), patch.dict(self.pages, {url: "<div>改版</div>"}):
                self.cache.cache.clear()
                self.assertEqual(hours.live_answer("今天闭馆吗", TODAY)["live"]["status"], "unverified")
        self.cache.cache.clear()
        self.download.side_effect = hours.ReadError("access")
        self.assertIn("访问权限", hours.live_answer("开馆时间", TODAY)["answer"])

    def test_routing_and_integrated_query(self):
        for query in ("书城焦点", "活动日历", "分馆开放时间", "医学图书馆开门吗", "今天有什么讲座", "如何借书"):
            self.assertFalse(hours.needs_hours(query))
        self.pages[hours.NOTICES] = LIST.replace("闭馆通知", "论文提交")
        result = run_query("证卡处今天几点开门？", None, [])
        self.assertIn("live", result)
        self.assertEqual(result["sources"][0]["page_id"], 14)
        self.assertIn("证卡处", result["answer"])
        self.assertEqual(self.download.call_count, 2)

    def test_untrusted_detail_rejected(self):
        with self.assertRaises(hours.ReadError):
            hours.read_notices(LIST.replace("a" * 32, "https://example.org/page"))

    def test_concurrent_reads(self):
        release = Event()
        def blocked(url):
            release.wait(2)
            return TABLE

        self.download.side_effect = blocked
        with ThreadPoolExecutor(4) as pool:
            requests = [pool.submit(self.cache.get, hours.HOURS) for _ in range(4)]
            release.set()
            for request in requests:
                self.assertEqual(len(request.result()[0].data), 2)
        self.download.assert_called_once()
