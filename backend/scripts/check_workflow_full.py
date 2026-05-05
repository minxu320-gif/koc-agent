#!/usr/bin/env python3
"""全方位工作流自检：健康链、diagnostics、可选 LLM ping、SSE 直到 result/completed 或超时。

用法::
    cd backend
    python scripts/check_workflow_full.py --base http://127.0.0.1:8001
    python scripts/check_workflow_full.py --base http://127.0.0.1:8001 --skip-llm --sse-max-seconds 120
"""

from __future__ import annotations

import argparse
import http.client
import json
import sys
import time
import urllib.error
import urllib.parse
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


def probe_sse_until_result(
    base: str,
    query: str,
    *,
    max_seconds: float,
    read_chunk_timeout: float,
) -> tuple[bool, str, list[dict]]:
    """返回 (got_result_completed, 说明, 已解析事件列表)。"""
    u = urllib.parse.urlparse(base)
    host = u.hostname or "127.0.0.1"
    port = u.port or (443 if u.scheme == "https" else 80)
    path = "/api/v1/workflow/stream?" + urllib.parse.urlencode({"query": query, "user_id": "full_check"})
    events: list[dict] = []
    buf = b""
    t0 = time.monotonic()

    try:
        conn = http.client.HTTPConnection(host, port, timeout=read_chunk_timeout)
        conn.request("GET", path, headers={"Accept": "text/event-stream"})
        resp = conn.getresponse()
        if resp.status != 200:
            body = resp.read(8000).decode("utf-8", errors="replace")
            conn.close()
            return False, f"SSE HTTP {resp.status} {body[:300]}", events
        if conn.sock is not None:
            conn.sock.settimeout(read_chunk_timeout)
    except Exception as exc:  # noqa: BLE001
        return False, f"SSE 连接失败: {exc}", events

    try:
        while time.monotonic() - t0 < max_seconds:
            chunk = resp.read(4096)
            if not chunk:
                break
            buf += chunk
            while b"\n\n" in buf:
                block, buf = buf.split(b"\n\n", 1)
                for line in block.split(b"\n"):
                    if not line.startswith(b"data: "):
                        continue
                    raw = line[6:].decode("utf-8", errors="replace").strip()
                    if not raw:
                        continue
                    try:
                        obj = json.loads(raw)
                    except json.JSONDecodeError:
                        continue
                    events.append(obj)
                    step = str(obj.get("step", ""))
                    status = str(obj.get("status", "")).lower()
                    if step == "result" and status == "completed":
                        conn.close()
                        return True, f"共 {len(events)} 条 SSE 事件后收到 result/completed", events
        conn.close()
        return False, f"{max_seconds}s 内未收到 result/completed（共 {len(events)} 条事件）", events
    except Exception as exc:  # noqa: BLE001
        try:
            conn.close()
        except Exception:
            pass
        return False, f"SSE 读流异常: {exc}（已收 {len(events)} 条）", events


def main() -> int:
    ap = argparse.ArgumentParser(description="Full workflow API + SSE probe")
    ap.add_argument("--base", default="http://127.0.0.1:8001")
    ap.add_argument("--get-timeout", type=float, default=8.0)
    ap.add_argument("--skip-llm", action="store_true")
    ap.add_argument("--llm-timeout", type=float, default=45.0)
    ap.add_argument("--skip-sse", action="store_true")
    ap.add_argument("--sse-max-seconds", type=float, default=180.0)
    ap.add_argument("--sse-read-timeout", type=float, default=60.0)
    ap.add_argument("--sse-query", default="只回复一个词：OK")
    ap.add_argument("--skip-run", action="store_true")
    ap.add_argument("--run-timeout", type=float, default=300.0)
    args = ap.parse_args()
    base = args.base.rstrip("/")
    print(f"=== check_workflow_full base={base} ===", flush=True)

    ok = True

    # 1) 基础链
    for url, name in [
        (f"{base}/health", "GET /health"),
        (f"{base}/api/v1/health", "GET /api/v1/health"),
        (f"{base}/api/v1/workflow/diagnostics", "GET /workflow/diagnostics"),
    ]:
        code, data = http_get(url, args.get_timeout)
        if code == 200:
            print(f"[OK] {name}", flush=True)
        else:
            ok = False
            print(f"[NG] {name} -> HTTP {code} {data}", flush=True)

    # 2) LLM
    if not args.skip_llm:
        url = f"{base}/api/v1/health/llm"
        print(f"[..] GET /api/v1/health/llm (timeout={args.llm_timeout}s)", flush=True)
        code, data = http_get(url, args.llm_timeout)
        if code == 200 and isinstance(data, dict) and data.get("llm") == "ok":
            print("[OK] LLM 最小请求成功", flush=True)
        else:
            ok = False
            print(f"[NG] LLM -> HTTP {code} {str(data)[:500]}", flush=True)

    # 3) SSE（与前端 EventSource 同源）
    if not args.skip_sse:
        print(
            f"[..] SSE /workflow/stream (max={args.sse_max_seconds}s, read_timeout={args.sse_read_timeout}s)",
            flush=True,
        )
        got, msg, evs = probe_sse_until_result(
            base,
            args.sse_query,
            max_seconds=args.sse_max_seconds,
            read_chunk_timeout=args.sse_read_timeout,
        )
        if got:
            print(f"[OK] SSE: {msg}", flush=True)
        else:
            ok = False
            print(f"[NG] SSE: {msg}", flush=True)
        if evs:
            tail = evs[-5:]
            print("    最后几条事件 step/status:", flush=True)
            for e in tail:
                print(f"      - {e.get('step')!r} / {e.get('status')!r}", flush=True)

    # 4) POST /workflow/run（闭环，可能很慢）
    if not args.skip_run:
        print(f"[..] POST /workflow/run (timeout={args.run_timeout}s)", flush=True)
        code, data = http_post_json(
            f"{base}/api/v1/workflow/run",
            {"query": args.sse_query, "user_id": "full_check"},
            args.run_timeout,
        )
        if code == 200 and isinstance(data, dict) and data.get("result"):
            it = data.get("iterations") or []
            print(f"[OK] POST /run 返回 result，iterations={len(it)}", flush=True)
        else:
            ok = False
            print(f"[NG] POST /run HTTP {code} {str(data)[:600]}", flush=True)

    print(f"=== 汇总: {'全部通过' if ok else '存在失败项'} ===", flush=True)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
