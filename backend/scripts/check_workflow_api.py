#!/usr/bin/env python3
"""检查工作流 API 是否正常（需先启动后端：uvicorn main:app --reload）。

用法::
    cd backend
    python scripts/check_workflow_api.py
    python scripts/check_workflow_api.py --base http://127.0.0.1:8000 --run-smoke
"""

from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.request


def http_get(url: str, timeout: float) -> tuple[int, object]:
    req = urllib.request.Request(url, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read().decode("utf-8", errors="replace")
            try:
                return r.status, json.loads(raw)
            except json.JSONDecodeError:
                return r.status, raw
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", errors="replace")
        try:
            return e.code, json.loads(raw)
        except json.JSONDecodeError:
            return e.code, raw
    except Exception as exc:  # noqa: BLE001
        return -1, str(exc)


def http_post_json(url: str, body: dict, timeout: float) -> tuple[int, object]:
    data = json.dumps(body, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        method="POST",
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read().decode("utf-8", errors="replace")
            try:
                return r.status, json.loads(raw)
            except json.JSONDecodeError:
                return r.status, raw
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", errors="replace")
        try:
            return e.code, json.loads(raw)
        except json.JSONDecodeError:
            return e.code, raw
    except Exception as exc:  # noqa: BLE001
        return -1, str(exc)


def main() -> int:
    ap = argparse.ArgumentParser(description="Probe KOC workflow HTTP API")
    ap.add_argument("--base", default="http://127.0.0.1:8000", help="API 根地址")
    ap.add_argument("--timeout", type=float, default=5.0, help="GET 超时（秒）")
    ap.add_argument(
        "--run-smoke",
        action="store_true",
        help="POST /workflow/run 做一次短请求（可能很慢，默认 300s 超时）",
    )
    ap.add_argument("--run-timeout", type=float, default=300.0, help="POST /run 超时（秒）")
    args = ap.parse_args()
    base = args.base.rstrip("/")
    print(f"check_workflow_api: base={base} get_timeout={args.timeout}s", flush=True)

    checks: list[tuple[str, str]] = [
        (f"{base}/health", "根 /health"),
        (f"{base}/api/v1/health", "v1 /api/v1/health（postgres/redis）"),
        (f"{base}/api/v1/workflow/diagnostics", "工作流 /workflow/diagnostics"),
    ]

    all_ok = True
    for url, name in checks:
        code, data = http_get(url, args.timeout)
        if code == 200:
            preview = json.dumps(data, ensure_ascii=False) if isinstance(data, dict) else str(data)
            print(f"[OK] {name}\n     {url}\n     -> {preview[:400]}")
        else:
            all_ok = False
            print(f"[NG] {name}\n     {url}\n     HTTP {code} {data}")

    if args.run_smoke:
        url = f"{base}/api/v1/workflow/run"
        print(f"\n[..] POST 冒烟: {url}（timeout={args.run_timeout}s）")
        code, data = http_post_json(
            url,
            {"query": "只回复两个字：测试", "user_id": "api_check"},
            args.run_timeout,
        )
        if code == 200 and isinstance(data, dict):
            it = data.get("iterations")
            why = (data.get("why_best") or "")[:120]
            print(f"[OK] /workflow/run iterations={len(it) if isinstance(it, list) else '?'} why_best[:120]={why!r}")
        else:
            all_ok = False
            print(f"[NG] /workflow/run HTTP {code} {str(data)[:500]}")

    if not all_ok:
        print(
            "\n若全部为连接失败：请先在本机启动后端，例如:\n"
            "  cd koc-agent/backend && .venv\\Scripts\\python -m uvicorn main:app --host 127.0.0.1 --port 8000",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
