"""Durable batches for local feedback analysis."""

import argparse
import json
import logging
import threading
import time
import uuid
from contextlib import closing, contextmanager
from pathlib import Path

from feedback_deepseek import AnalysisUnavailable, analyze_feedback
from feedback_report import analyze, publish, remove_report, report_complete
from feedback_store import FeedbackStore
from search_baseline import ROOT

BATCH_SIZE = 8
LEASE_SECONDS = 600
MAX_ATTEMPTS = 3


class FeedbackAnalysis:
    def __init__(self, store, reports=None, analyzer=analyze_feedback):
        self.store = store
        self.reports = Path(reports or store.path.parent / "feedback_reports")
        self.analyzer = analyzer
        self.wake = threading.Event()
        self.stop = threading.Event()

    @contextmanager
    def transaction(self):
        with closing(self.store.connect()) as database, database:
            database.execute("BEGIN IMMEDIATE")
            self.store.expire(database)
            database.execute("""
                CREATE TABLE IF NOT EXISTS analysis_batches (
                    batch_id TEXT PRIMARY KEY, members TEXT NOT NULL,
                    status TEXT NOT NULL, attempts INTEGER NOT NULL,
                    next_at REAL NOT NULL, error TEXT, created REAL NOT NULL
                )
            """)
            yield database

    def inventory(self, database):
        records = {}
        likes = 0
        rows = database.execute("SELECT record FROM feedback WHERE record IS NOT NULL ORDER BY changed_at, request_id")
        for row in rows:
            item = json.loads(row["record"])
            if item.get("feedback_type") == "helpful":
                likes += 1
            elif (item.get("feedback_type") == "not_helpful" and item.get("scope") == "round"
                  and item.get("reasons") and ("其他" not in item["reasons"] or item.get("detail", "").strip())):
                records[item["feedback_id"]] = item
        return records, likes

    def reconcile(self, database, records):
        occupied = set()
        for row in database.execute("SELECT * FROM analysis_batches").fetchall():
            batch_id = row["batch_id"]
            members = set(json.loads(row["members"]))
            if not members.issubset(records):
                remove_report(self.reports, batch_id)
                if row["status"] in ("done", "retired") and members.intersection(records):
                    database.execute("UPDATE analysis_batches SET status='retired' WHERE batch_id=?", (batch_id,))
                    occupied.update(members)
                else:
                    database.execute("DELETE FROM analysis_batches WHERE batch_id=?", (batch_id,))
                continue
            if row["status"] == "running" and report_complete(self.reports, batch_id):
                database.execute("UPDATE analysis_batches SET status='done',error=NULL WHERE batch_id=?", (batch_id,))
            occupied.update(members)
        return [key for key in records if key not in occupied]

    def status(self):
        with self.transaction() as database:
            records, likes = self.inventory(database)
            pending = self.reconcile(database, records)
            batches = [dict(row) for row in database.execute(
                "SELECT batch_id,status,attempts,error FROM analysis_batches ORDER BY created")]
            return dict(helpful=likes, negative=len(records), pending=len(pending), batches=batches)

    def claim(self, retry=False):
        with self.transaction() as database:
            records, likes = self.inventory(database)
            pending = self.reconcile(database, records)
            now = time.time()
            row = database.execute("""
                SELECT * FROM analysis_batches
                WHERE (status='running' AND next_at<=?)
                   OR (status='failed' AND (? OR (next_at<=? AND attempts<?)))
                ORDER BY created LIMIT 1
            """, (now, retry, now, MAX_ATTEMPTS)).fetchone()
            if row:
                batch_id = row["batch_id"]
                attempt = row["attempts"] + 1
                members = json.loads(row["members"])
                database.execute("""
                    UPDATE analysis_batches SET status='running', attempts=?, next_at=?, error=NULL
                    WHERE batch_id=?
                """, (attempt, now + LEASE_SECONDS, batch_id))
            elif len(pending) >= BATCH_SIZE:
                batch_id = uuid.uuid4().hex
                members = pending[:BATCH_SIZE]
                attempt = 1
                database.execute("INSERT INTO analysis_batches VALUES (?,?,'running',1,?,NULL,?)",
                                 (batch_id, json.dumps(members), now + LEASE_SECONDS, now))
            else:
                return None
            return batch_id, attempt, [records[key] for key in members], likes

    def run_once(self, retry=False):
        job = self.claim(retry)
        if not job:
            return None
        batch_id, attempt, entries, likes = job
        failure = None
        try:
            try:
                report = self.analyzer(batch_id, entries, likes)
            except AnalysisUnavailable:
                if attempt < MAX_ATTEMPTS:
                    raise
                report = analyze(batch_id, entries, likes)
                report["fallback"] = "deepseek_unavailable"
                logging.warning("反馈批次 %s 已改用本地分析", batch_id)
        except Exception as error:
            failure = type(error).__name__
        with self.transaction() as database:
            records, _ = self.inventory(database)
            self.reconcile(database, records)
            row = database.execute("SELECT status, attempts FROM analysis_batches WHERE batch_id=?",
                                   (batch_id,)).fetchone()
            if not row or row["status"] != "running" or row["attempts"] != attempt:
                return "superseded"
            if not failure:
                try:
                    publish(self.reports, report)
                except Exception as error:
                    failure = type(error).__name__
            state = "failed" if failure else "done"
            reason = failure or report.get("fallback")
            database.execute("UPDATE analysis_batches SET status=?,error=?,next_at=? WHERE batch_id=?",
                             (state, reason, time.time() + 60 * min(attempt, 10), batch_id))
        if failure:
            logging.warning("反馈批次 %s 分析失败 (%s)，可运行 python feedback_analysis.py --retry", batch_id, failure)
        else:
            logging.info("反馈报告已生成 %s", self.reports / batch_id)
        return state

    def worker(self):
        while not self.stop.is_set():
            self.wake.clear()
            try:
                while not self.stop.is_set() and self.run_once():
                    pass
            except Exception as error:
                logging.warning("反馈分析暂不可用 (%s)", type(error).__name__)
            self.wake.wait(60)


def main():
    parser = argparse.ArgumentParser(description="查看反馈统计，或手动处理一批反馈")
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--retry", action="store_true", help="优先重试最早一个失败批次")
    action.add_argument("--run", action="store_true", help="按正常调度处理一个批次")
    args = parser.parse_args()
    service = FeedbackAnalysis(FeedbackStore(ROOT / "round_feedback.sqlite3"))
    if args.retry or args.run:
        print(service.run_once(retry=args.retry) or "没有可运行的批次")
    print(json.dumps(service.status(), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
