#!/usr/bin/env python3
"""
Simple API smoke test runner for Pilot Ready Pro endpoints.

Usage example:
python test_api_services.py \
  --base-url https://api.pilotready.pro/api/v1 \
  --email test@example.com \
  --password password123 \
  --exam-id 1
"""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any, Dict, Optional
from urllib import error, request


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Pilot Ready Pro API smoke tests")
    parser.add_argument("--base-url", required=True, help="API base URL, e.g. https://api.pilotready.pro/api/v1")
    parser.add_argument("--email", required=True, help="User email for login")
    parser.add_argument("--password", required=True, help="User password for login")
    parser.add_argument("--new-password", default=None, help="Optional new password for change-password test")
    parser.add_argument("--exam-id", type=int, default=1, help="Exam ID used for finish endpoint")
    parser.add_argument("--timeout", type=int, default=20, help="HTTP timeout in seconds")
    parser.add_argument("--question-count", type=int, default=20, help="Question count requested at exam start")
    parser.add_argument("--skip-password-change", action="store_true", help="Skip PUT /auth/password test")
    parser.add_argument("--skip-finish", action="store_true", help="Skip POST /exams/{id}/finish test")
    return parser.parse_args()


def make_request(
    method: str,
    url: str,
    timeout: int,
    body: Optional[Dict[str, Any]] = None,
    token: Optional[str] = None,
) -> Dict[str, Any]:
    headers = {"Accept": "application/json"}
    data = None

    if body is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(body).encode("utf-8")

    if token:
        headers["Authorization"] = f"Bearer {token}"

    req = request.Request(url=url, data=data, method=method.upper(), headers=headers)

    try:
        with request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            parsed = _safe_json(raw)
            return {"ok": True, "status": resp.status, "body_raw": raw, "body_json": parsed}
    except error.HTTPError as http_err:
        raw = http_err.read().decode("utf-8", errors="replace")
        parsed = _safe_json(raw)
        return {"ok": False, "status": http_err.code, "body_raw": raw, "body_json": parsed}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "status": None, "body_raw": str(exc), "body_json": None}


def _safe_json(raw: str) -> Optional[Dict[str, Any]]:
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else {"_value": parsed}
    except Exception:  # noqa: BLE001
        return None


def print_result(name: str, result: Dict[str, Any]) -> None:
    status = result["status"]
    print(f"\n=== {name} ===")
    print(f"status: {status}")
    if result["body_json"] is not None:
        print("json:", json.dumps(result["body_json"], ensure_ascii=False))
    else:
        print("body:", result["body_raw"][:500])


def expect_status(name: str, result: Dict[str, Any], expected: set[int]) -> None:
    if result["status"] not in expected:
        print_result(name, result)
        expected_str = ", ".join(str(x) for x in sorted(expected))
        raise RuntimeError(f"{name} failed: expected [{expected_str}], got [{result['status']}]")


def main() -> int:
    args = parse_args()
    base = args.base_url.rstrip("/")

    # 1) Login
    login = make_request(
        method="POST",
        url=f"{base}/auth/login",
        timeout=args.timeout,
        body={"email": args.email, "password": args.password},
    )
    print_result("POST /auth/login", login)
    expect_status("POST /auth/login", login, {200})

    token = (login.get("body_json") or {}).get("access_token")
    if not token:
        raise RuntimeError("Login response does not include access_token")

    # 2) Get profile
    me_get = make_request(
        method="GET",
        url=f"{base}/me",
        timeout=args.timeout,
        token=token,
    )
    print_result("GET /me", me_get)
    expect_status("GET /me", me_get, {200})

    # 3) Patch profile
    me_patch = make_request(
        method="PATCH",
        url=f"{base}/me",
        timeout=args.timeout,
        token=token,
        body={"full_name": "API Test User", "phone": "+90 555 111 22 33"},
    )
    print_result("PATCH /me", me_patch)
    expect_status("PATCH /me", me_patch, {200})

    # 3b) Exam catalog (OpenAPI: GET /exams, GET /exams/{exam_id})
    exams_list = make_request(
        method="GET",
        url=f"{base}/exams",
        timeout=args.timeout,
        token=token,
    )
    print_result("GET /exams", exams_list)
    expect_status("GET /exams", exams_list, {200})

    exam_detail = make_request(
        method="GET",
        url=f"{base}/exams/{args.exam_id}",
        timeout=args.timeout,
        token=token,
    )
    print_result("GET /exams/{exam_id}", exam_detail)
    expect_status("GET /exams/{exam_id}", exam_detail, {200, 404})

    # 4) Exam history
    history = make_request(
        method="GET",
        url=f"{base}/me/exam-history?limit=20&offset=0",
        timeout=args.timeout,
        token=token,
    )
    print_result("GET /me/exam-history", history)
    expect_status("GET /me/exam-history", history, {200})

    # 5) Start + finish exam (optional)
    if not args.skip_finish:
        start = make_request(
            method="POST",
            url=f"{base}/exams/{args.exam_id}/start",
            timeout=args.timeout,
            token=token,
            body={"question_count": args.question_count},
        )
        print_result("POST /exams/{exam_id}/start", start)
        expect_status("POST /exams/{exam_id}/start", start, {200, 404, 422})

        if start["status"] != 200:
            raise RuntimeError("Exam start failed, finish test cannot continue")

        start_json = start.get("body_json") or {}
        attempt_id = start_json.get("attempt_id")
        questions = start_json.get("questions") or []
        if not attempt_id:
            raise RuntimeError("Start response does not include attempt_id")

        # Send a tiny answer set keyed by question_no.
        answers: Dict[str, Any] = {}
        for question in questions[:2]:
            q_no = question.get("question_no")
            if q_no is not None:
                answers[str(q_no)] = "A"

        finish = make_request(
            method="POST",
            url=f"{base}/exams/{args.exam_id}/finish",
            timeout=args.timeout,
            token=token,
            body={
                "attempt_id": int(attempt_id),
                "answers": answers,
            },
        )
        print_result("POST /exams/{exam_id}/finish", finish)
        expect_status("POST /exams/{exam_id}/finish", finish, {200, 404, 422})

        if finish["status"] == 200:
            detail = make_request(
                method="GET",
                url=f"{base}/me/exam-history/{int(attempt_id)}",
                timeout=args.timeout,
                token=token,
            )
            print_result("GET /me/exam-history/{attempt_id}", detail)
            expect_status("GET /me/exam-history/{attempt_id}", detail, {200})

    # 6) Change password (optional)
    if not args.skip_password_change and args.new_password:
        change_password = make_request(
            method="PUT",
            url=f"{base}/auth/password",
            timeout=args.timeout,
            token=token,
            body={"current_password": args.password, "new_password": args.new_password},
        )
        print_result("PUT /auth/password", change_password)
        expect_status("PUT /auth/password", change_password, {204, 422})

    # 7) Logout
    logout = make_request(
        method="POST",
        url=f"{base}/auth/logout",
        timeout=args.timeout,
        token=token,
    )
    print_result("POST /auth/logout", logout)
    expect_status("POST /auth/logout", logout, {204})

    print("\nAll requested smoke tests completed.")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:  # noqa: BLE001
        print(f"\nERROR: {exc}")
        raise SystemExit(1)
