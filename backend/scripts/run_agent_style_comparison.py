from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

import httpx


API = "http://127.0.0.1:8010/api/v1"
PROMPT = "为端侧 AI 芯片做一份 7 页产品发布会，深海蓝赛博科技感，强调技术路径、真实应用和商业落地"
OUTPUT = (
    Path(__file__).resolve().parents[1]
    / "data"
    / "pptagent"
    / "comparison"
    / "B_agent_ppt_master_ai_chip_launch.pptx"
)


def request(client: httpx.Client, method: str, path: str, **kwargs) -> dict:
    response = client.request(method, f"{API}{path}", **kwargs)
    response.raise_for_status()
    return response.json()


def wait_for_run(client: httpx.Client, run_id: str, timeout: float = 600) -> dict:
    deadline = time.monotonic() + timeout
    previous = None
    while time.monotonic() < deadline:
        run = request(client, "GET", f"/agent/runs/{run_id}")
        state = (run.get("status"), run.get("current_step"))
        if state != previous:
            print(
                json.dumps(
                    {"run": run_id, "status": state[0], "step": state[1]},
                    ensure_ascii=False,
                ),
                flush=True,
            )
            previous = state
        if run.get("status") in {
            "awaiting_confirmation",
            "completed",
            "failed",
            "canceled",
        }:
            return run
        time.sleep(2)
    raise TimeoutError(f"Agent run {run_id} did not finish within {timeout:.0f}s")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--deck-id")
    parser.add_argument("--session-id")
    parser.add_argument("--target-slide-id")
    parser.add_argument("--prompt", default=PROMPT)
    args = parser.parse_args()
    if bool(args.deck_id) != bool(args.session_id):
        parser.error("--deck-id and --session-id must be provided together")

    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    with httpx.Client(timeout=30, trust_env=False) as client:
        if args.deck_id:
            deck = request(client, "GET", f"/decks/{args.deck_id}")
            project = {"id": deck["project_id"]}
            session = {"id": args.session_id}
        else:
            project = request(
                client,
                "POST",
                "/projects",
                json={"name": "A/B 对比测试 · 端侧 AI 芯片"},
            )
            blank_ir = {
                "deck_id": "pending",
                "title": "端侧 AI 芯片产品发布会",
                "version": 1,
                "slides": [
                    {
                        "id": "slide-1",
                        "width": 13.333,
                        "height": 7.5,
                        "background": {"color": "#FFFFFF"},
                        "elements": [],
                    }
                ],
            }
            deck = request(
                client,
                "POST",
                "/decks",
                json={
                    "project_id": project["id"],
                    "title": "B版 · Agent + ppt-master",
                    "ir": blank_ir,
                },
            )
            session = request(
                client,
                "POST",
                "/agent/sessions",
                json={"project_id": project["id"], "deck_id": deck["id"]},
            )
        run = request(
            client,
            "POST",
            f"/agent/sessions/{session['id']}/messages",
            json={
                "content": args.prompt,
                "attachments": [],
                "target_slide_id": args.target_slide_id,
                "skill_names": ["ppt-master"],
            },
        )
        run = wait_for_run(client, run["id"])
        if run["status"] == "awaiting_confirmation":
            print("方案已生成，自动确认并继续制作。", flush=True)
            request(client, "POST", f"/agent/runs/{run['id']}/confirm")
            run = wait_for_run(client, run["id"])
        if run["status"] != "completed":
            tasks = request(client, "GET", f"/agent/runs/{run['id']}/tasks")
            print(
                json.dumps({"run": run, "tasks": tasks}, ensure_ascii=False, indent=2)
            )
            raise RuntimeError(run.get("error") or f"Agent ended with {run['status']}")

        deck = request(client, "GET", f"/decks/{deck['id']}")
        response = client.get(f"{API}/decks/{deck['id']}/download", timeout=60)
        response.raise_for_status()
        OUTPUT.write_bytes(response.content)
        print(
            json.dumps(
                {
                    "project_id": project["id"],
                    "deck_id": deck["id"],
                    "run_id": run["id"],
                    "provider": run.get("provider"),
                    "review_round": run.get("review_round"),
                    "tokens_used": run.get("tokens_used"),
                    "slides": len(deck["ir"]["slides"]),
                    "layout_engine": deck["ir"]
                    .get("metadata", {})
                    .get("layout_engine"),
                    "output": str(OUTPUT),
                    "bytes": OUTPUT.stat().st_size,
                },
                ensure_ascii=False,
                indent=2,
            )
        )


if __name__ == "__main__":
    main()
