"""Validate a curated catalog and build a static web app / Chrome popup."""

import argparse
import json
import re
import shutil
import subprocess
from pathlib import Path
from urllib.parse import urlsplit

HOME = Path(__file__).resolve().parents[1]


def text(value, field):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"请填写 {field}")
    return value.strip()


def check_url(url, origins):
    if re.search(r"[\s\\\x00-\x1f]", url):
        raise ValueError(f"无效地址 {url}")
    parsed = urlsplit(url)
    if (parsed.scheme != "https" or not parsed.hostname or parsed.username is not None
            or parsed.password is not None or parsed.port not in (None, 443)
            or f"https://{parsed.hostname}" not in origins):
        raise ValueError(f"链接超出已核实站点范围 {url}")


def validate(data):
    name = text(data.get("name"), "name")
    origins = data.get("origins")
    if not isinstance(origins, list) or not origins or len(name) > 60:
        raise ValueError("请声明 HTTPS 来源，站点名最多 60 字")
    for origin in origins:
        if not re.fullmatch(r"https://[a-z0-9.-]+", text(origin, "origin")):
            raise ValueError("来源须为小写 HTTPS 域名，不带路径或端口")
    pages = data.get("pages")
    if not isinstance(pages, list) or not pages:
        raise ValueError("至少提供一个页面")
    cleaned = []
    identifiers = set()
    for page in pages:
        row = {field: text(page.get(field), field) for field in ("id", "title", "url", "mode", "summary")}
        if row["id"] in identifiers:
            raise ValueError(f"重复编号 {row['id']}")
        identifiers.add(row["id"])
        check_url(row["url"], origins)
        if row["mode"] not in ("guide", "answer", "live", "personal"):
            raise ValueError("未知页面类型")
        if row["mode"] == "answer":
            row["evidence"] = text(page.get("evidence"), "evidence")
        tags = page.get("tasks", [])
        if not isinstance(tags, list):
            raise ValueError("tasks 须为数组")
        row["tasks"] = [text(tag, "task") for tag in tags]
        cleaned.append(row)
    return {"name": name, "pages": cleaned}


def build(data, output):
    catalog = validate(data)
    output.mkdir(parents=True, exist_ok=False)
    for filename in ("index.html", "styles.css", "rank.js", "app.js"):
        shutil.copyfile(HOME / "assets" / filename, output / filename)
    payload = json.dumps(catalog, ensure_ascii=True)
    (output / "catalog.js").write_text("const catalog = " + payload + ";\n", encoding="utf-8")
    manifest = {"manifest_version": 3, "name": catalog["name"], "version": "1.0.0",
                "action": {"default_popup": "index.html"}}
    (output / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("catalog", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--check", action="store_true", help="运行 catalog.cases 中的首位和无结果测试，需 Node.js")
    args = parser.parse_args()
    data = json.loads(args.catalog.read_text(encoding="utf-8-sig"))
    try:
        build(data, args.output)
        if args.check:
            if not data.get("cases") or not shutil.which("node"):
                raise ValueError("测试需要 Node.js 和非空 cases")
            subprocess.run(["node", str(HOME / "scripts" / "check.cjs"), str(args.output.resolve()),
                            str(args.catalog.resolve())], check=True)
    except (ValueError, FileExistsError, subprocess.CalledProcessError) as error:
        parser.error(str(error))
    print(args.output / "index.html")


if __name__ == "__main__":
    main()
