"""Synthetic trusted window issuing an approval only when the test models a person's click."""
from types import SimpleNamespace

from fastapi import FastAPI, Header, HTTPException
from fastapi.testclient import TestClient

from alture_jarvis.human_turn_api import human_turn_router
from alture_jarvis.human_turn_approval import HumanTurnApprovals
from alture_jarvis.local_computer import LocalComputerTools


def client_for(root):
    def auth(x_jarvis_token: str = Header("")):
        if x_jarvis_token != "fixture":
            raise HTTPException(401)

    db = root / "db"
    # Only the pure core predicate is exercised, with a synthetic data directory.
    local = object.__new__(LocalComputerTools)
    local.config = SimpleNamespace(data_dir=db)
    grants = {"read": [str(root / "in")], "write": [str(root / "out")]}
    approvals = HumanTurnApprovals()
    app = FastAPI()
    app.include_router(human_turn_router(db, auth, lambda: grants,
                                         sensitive_path=local._sensitive_path, approvals=approvals))
    client = TestClient(app, headers={"X-JARVIS-TOKEN": "fixture", "X-Turn-Session": approvals.open_session()})
    client.approvals = approvals
    client.grants = grants
    return client


def act(client, card, action, **fields):
    command = {"action": action, "revision": card["revision"], **fields}
    headers = {}
    if action in {"confirm", "confirm_output"}:
        headers["X-Turn-Approval"] = client.approvals.approve(client.headers["X-Turn-Session"], card["id"], command)
    return client.post(f"/v1/human-turns/{card['id']}/actions", json=command, headers=headers)
