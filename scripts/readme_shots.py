#!/usr/bin/env python3
"""Retakes the screenshots of readme.md, into docs/images/.

    make web-build
    uv run --locked python scripts/readme_shots.py

Once per computer: ``cd web && npx playwright install chromium``. With ``ffmpeg``
installed the PNGs are reduced to 256 colours, which keeps them small.

Everything shown is made up. The tickets below were written for these pictures,
and the three "machines" are the fake server of the tests, which looks each
answer up in this file and waits a moment before giving it. So speeds, times,
token counts and Arena scores in the pictures measure nothing.

``odt serve`` runs on an empty temporary directory, on 127.0.0.1 port
ODT_SHOTS_PORT (default 48800); the fake servers take free ports. The browser
part is readme_shots.mjs.
"""

from __future__ import annotations

import asyncio
import csv
import io
import json
import os
import random
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

import httpx

from odt.testing.fake_sd import MODEL as SD_MODEL
from odt.testing.fake_sd import FakeSdServer
from odt.testing.fake_server import FakeServer, LoopbackServer

ROOT = Path(__file__).resolve().parent.parent
IMAGES = ROOT / "docs" / "images"
MODELS = ["small:3b", "medium:8b", "large:14b"]
RUN_MODEL = "medium:8b"
#: host name -> (calls at once, seconds per call while the run is filling)
MACHINES = {"desk": (2, 1.4), "mini": (1, 2.3), "laptop": (1, 3.1)}
HELD = 3600.0  # a call that waits until the pictures are taken
CATEGORIES = ["delivery", "billing", "account", "defect", "question"]
URGENCIES = ["low", "normal", "high"]
LABELLED = 36  # rows with a gold label, out of all

# message | category | urgency | summary
TICKETS = """\
My parcel says delivered but there is nothing at the door.|delivery|high|Parcel marked delivered, not received
I was charged twice for the oak desk lamp.|billing|high|Double charge for a desk lamp
The reset link in the email has already expired when I open it.|account|normal|Password reset link expires at once
The kettle stopped heating after four days.|defect|normal|Kettle stopped heating after four days
Do you ship the standing desk to island addresses?|question|low|Asks about shipping to islands
The courier left the box in the rain and the rug is soaked.|delivery|normal|Rug soaked, left out in the rain
My invoice still shows the old company name.|billing|low|Invoice carries an old company name
I cannot sign in since I changed my phone number.|account|high|Locked out after changing phone number
One leg of the chair arrived cracked.|defect|normal|Chair leg cracked on arrival
How do I wash the linen throw without shrinking it?|question|low|Asks how to wash a linen throw
Tracking has not moved for nine days and the gift is for Friday.|delivery|high|Tracking stuck, gift needed by Friday
The discount code was accepted but the total did not change.|billing|normal|Discount code not applied to total
Please remove my old address from my profile.|account|low|Asks to delete an old address
The drawer runner came off the first time I opened it.|defect|normal|Drawer runner came off
Is the walnut finish the same as the one in the autumn range?|question|low|Asks about a walnut finish match
Half of my order came, the two cushions are missing.|delivery|normal|Two cushions missing from order
I returned the mirror three weeks ago and have no refund yet.|billing|high|Refund for returned mirror overdue
The account page shows someone else's order history.|account|high|Sees another customer's orders
The dimmer buzzes loudly at low brightness.|defect|normal|Dimmer buzzes at low brightness
Can I order spare screws for the bookshelf?|question|low|Asks for spare screws
Please change the delivery to next Tuesday, I am away until then.|delivery|normal|Wants delivery moved to Tuesday
Why is there a second shipping fee on my receipt?|billing|normal|Questions a second shipping fee
I never got the email to confirm my new account.|account|normal|Account confirmation email missing
The glass shade shattered when I switched the lamp on.|defect|high|Lamp shade shattered when switched on
What bulb does the reading lamp take?|question|low|Asks which bulb a lamp takes
The driver could not find the building and returned the parcel.|delivery|normal|Parcel returned, building not found
My card was charged although the order shows as cancelled.|billing|high|Charged for a cancelled order
How do I stop the weekly newsletter?|account|low|Wants to leave the newsletter
The zip on the storage bag broke within a week.|defect|low|Storage bag zip broke
Will the grey blanket be back in stock?|question|low|Asks about restock of a blanket
I received a blue vase but ordered the sand one.|delivery|normal|Wrong vase colour sent
The price dropped two days after I bought the table.|billing|low|Asks for price difference on a table
Two accounts exist for me, can you merge them?|account|low|Wants two accounts merged
The fan rattles and smells of burning plastic.|defect|high|Fan rattles and smells of burning
Does the outdoor bench need oiling before winter?|question|low|Asks about oiling a bench
The box arrived open and the instructions are missing.|delivery|low|Box open, instructions missing
VAT is not listed on the receipt and my employer needs it.|billing|normal|Needs a receipt showing VAT
Signing in loops back to the start page on my tablet.|account|normal|Sign-in loops on a tablet
The paint on the plant stand is peeling already.|defect|low|Paint peeling on plant stand
How long is the warranty on the coffee grinder?|question|low|Asks about grinder warranty
My order has been at the local depot since Monday.|delivery|normal|Order held at local depot
The payment failed but the money left my bank.|billing|high|Payment failed yet money taken
I want my account and data deleted.|account|normal|Requests account deletion
The scale shows a different weight every time.|defect|normal|Kitchen scale reads inconsistently
Can the sofa cover go in a tumble dryer?|question|low|Asks if sofa cover can be tumble dried
The neighbour signed for my parcel and has now moved away.|delivery|high|Parcel signed for by a departed neighbour
I was billed for gift wrapping I did not choose.|billing|normal|Unwanted gift wrapping charge
My saved basket disappeared after the update.|account|low|Saved basket disappeared
The mattress topper has a long tear along the seam.|defect|normal|Mattress topper torn at seam
Are the oven gloves heat rated?|question|low|Asks about glove heat rating
You delivered to my old flat even though I updated the address.|delivery|high|Delivered to old address
Can I pay the rest of the order by bank transfer?|billing|low|Asks to pay by bank transfer
The verification code never arrives by text message.|account|high|Text verification code not arriving
The clock loses ten minutes a day.|defect|low|Wall clock runs slow
Which size of cover fits the round table?|question|low|Asks which table cover fits
The delivery window passed and nobody came.|delivery|normal|Missed delivery window
My refund went to a card I closed last month.|billing|high|Refund sent to a closed card
I am getting password reset emails I did not ask for.|account|high|Unrequested password reset emails
The handle of the pan is loose and gets very hot.|defect|high|Loose pan handle overheats
Do you offer the shelf brackets in black?|question|low|Asks for black shelf brackets
"""

#: Messages whose urgency the second call disputes, and why: those are flagged.
DISPUTED = {
    "I never got the email to confirm": "without it the customer cannot get in",
    "My saved basket disappeared": "a lost basket can stop an order",
    "VAT is not listed": "an employer's deadline could make this high",
    "Please remove my old address": "personal data is involved",
    "Why is there a second shipping fee": "money is involved",
}
#: The rows each model gets wrong, out of the labelled ones.
WRONG = {
    "small:3b": {0, 2, 9, 13, 25, 30, 32},
    "medium:8b": {25, 30, 32},
    "large:14b": {30, 32},
}
NEAR = {
    "delivery": "defect",
    "billing": "account",
    "account": "billing",
    "defect": "delivery",
    "question": "account",
}


def tickets() -> list[dict[str, str]]:
    """In a mixed but fixed order."""
    names = ("message", "category", "urgency", "summary")
    lines = TICKETS.splitlines()
    random.Random(4).shuffle(lines)
    return [dict(zip(names, line.split("|"), strict=True)) for line in lines]


def data_csv() -> bytes:
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(["ticket", "message"])
    for index, ticket in enumerate(tickets()):
        writer.writerow([f"T-{4101 + index}", ticket["message"]])
    return out.getvalue().encode()


def why(column: str, ticket: dict[str, str], category: str) -> str:
    if column == "category":
        return f"{ticket['summary']}: a {category} matter."
    return {
        "low": "Nothing is blocked and no date is given.",
        "normal": "Needs a reply, but can wait a day or two.",
        "high": "Money, access, safety or a deadline is at stake.",
    }[ticket["urgency"]]


def answer(model: str, request: dict[str, Any]) -> dict[str, Any]:
    """What a fake machine says: looked up in TICKETS, never worked out."""
    system, user = (message["content"] for message in request["messages"][:2])
    found = [(i, t) for i, t in enumerate(tickets()) if t["message"] in user]
    row, ticket = found[0]
    if system.startswith("You check one label"):
        reason = next((why for start, why in DISPUTED.items() if start in user), None)
        return {"ok": reason is None, "reason": reason or "it fits the message"}
    if "Summarise" in user:
        return {"answer": ticket["summary"]}
    if "Which team" in user:
        category = ticket["category"]
        if row in WRONG[model]:
            category = NEAR[category]
        return {"answer": category, "explanation": why("category", ticket, category)}
    return {"answer": ticket["urgency"], "explanation": why("urgency", ticket, "")}


class Machine:
    """A fake server that takes its time. ``delay`` may change while a call waits."""

    def __init__(self, delay: float) -> None:
        self.delay = delay
        self.inner = FakeServer(mode="ollama")
        self.inner.model_tags = list(MODELS)
        self.inner.context_length = 8192
        self.inner.script = answer
        self.per_model = {"small:3b": 0.5, "medium:8b": 1.0, "large:14b": 1.9}

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        body, more = b"", True
        while more:
            message = await receive()
            body += message.get("body", b"")
            more = message.get("more_body", False)
        if scope["path"] == "/v1/chat/completions":
            request = json.loads(body)
            started = time.monotonic()
            while time.monotonic() - started < self.delay * self.per_model[request["model"]]:
                await asyncio.sleep(0.05)
            said = sum(len(m["content"]) for m in request["messages"])
            self.inner.prompt_tokens = said // 4
            self.inner.completion_tokens = len(json.dumps(answer(request["model"], request))) // 4

        async def again() -> dict[str, Any]:
            return {"type": "http.request", "body": body, "more_body": False}

        await self.inner(scope, again, send)


COLUMNS: list[dict[str, Any]] = [
    {
        "name": "category",
        "type": "category",
        "options": CATEGORIES,
        "prompt": "Which team should handle this message?",
        "context": ["message"],
    },
    {
        "name": "urgency",
        "type": "category",
        "options": URGENCIES,
        "prompt": "How urgent is this message?",
        "context": ["message"],
        "extra": {"quality": {"verify": {"by": [RUN_MODEL]}}},
    },
    {
        "name": "summary",
        "type": "text",
        "prompt": "Summarise the message in under eight words.",
        "context": ["message"],
        "explain": False,
    },
]


def checked(response: httpx.Response) -> Any:
    if response.is_error:
        raise SystemExit(f"{response.request.method} {response.request.url.path}: {response.text}")
    return response.json() if response.content else None


def wait_for(what: str, ready: Any, seconds: float = 240.0) -> Any:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        found = ready()
        if found:
            return found
        time.sleep(0.2)
    raise SystemExit(f"timed out waiting for {what}")


def answers(url: str) -> bool:
    try:
        return httpx.get(f"{url}/login", timeout=2).status_code == 200
    except httpx.TransportError:
        return False


def browser(url: str, token: str, shots: list[dict[str, Any]]) -> None:
    job = {"url": url, "out": str(IMAGES), "shots": shots}
    environment = os.environ | {"ODT_SHOTS_TOKEN": token, "ODT_SHOTS_JOB": json.dumps(job)}
    subprocess.run(
        ["node", str(ROOT / "scripts" / "readme_shots.mjs")], env=environment, check=True
    )


def shrink(path: Path) -> None:
    """To a 256-colour PNG: flat screens lose nothing a reader can see."""
    small = path.with_suffix(".small.png")
    palette = "split[a][b];[a]palettegen=stats_mode=full[p];[b][p]paletteuse=dither=none"
    command = ["ffmpeg", "-v", "error", "-y", "-i", str(path), "-vf", palette, str(small)]
    subprocess.run(command, check=True)
    if small.stat().st_size < path.stat().st_size:
        small.replace(path)
    else:
        small.unlink()


def take(client: httpx.Client, url: str, token: str, machines: dict[str, Machine]) -> None:
    project = checked(client.post("/api/projects", json={"name": "Support tickets"}))["id"]
    upload = {"file": ("tickets.csv", data_csv(), "text/csv")}
    checked(client.post(f"/api/projects/{project}/dataset", files=upload))
    columns = {
        spec["name"]: checked(client.post(f"/api/projects/{project}/columns", json=spec))["id"]
        for spec in COLUMNS
    }

    # A run caught part-way: enough rows filled to see, and calls in flight.
    for name, machine in machines.items():
        machine.delay = MACHINES[name][1]
    run = checked(client.post(f"/api/projects/{project}/runs", json={"models": [RUN_MODEL]}))["id"]

    def state() -> Any:
        return checked(client.get(f"/api/runs/{run}"))

    def hold_at(done: int) -> None:
        wait_for(f"{done} cells", lambda: state()["counts"]["done"] >= done)
        for machine in machines.values():
            machine.delay = HELD
        time.sleep(max(seconds for _, seconds in MACHINES.values()) + 1)

    hold_at(36)
    cockpit = {"name": "run", "path": f"/runs/{run}", "see": "T-4101"}
    browser(url, token, [cockpit | {"width": 1360, "height": 850, "scale": 1, "cell": "defect"}])

    for name, machine in machines.items():
        machine.delay = MACHINES[name][1] / 3
    hold_at(114)
    phone = {"name": "phone", "path": f"/runs/{run}", "see": "Run status"}
    browser(url, token, [phone | {"width": 390, "height": 600, "scale": 2, "mobile": True}])

    checked(client.post(f"/api/runs/{run}/stop"))

    # Gold labels, then an Arena of three models on those rows.
    labels = [{"row": i, "value": t["category"]} for i, t in enumerate(tickets()[:LABELLED])]
    gold = {"column_id": columns["category"], "labels": labels}
    checked(client.post(f"/api/projects/{project}/gold", json=gold))
    for machine in machines.values():
        machine.delay = 1.5
    contenders = [{"models": [model]} for model in MODELS]
    arena = checked(
        client.post(
            f"/api/projects/{project}/arenas",
            json={"column_id": columns["category"], "contenders": contenders},
        )
    )["id"]
    wait_for("the Arena", lambda: checked(client.get(f"/api/arenas/{arena}"))["finished"])
    wide = {"width": 1280, "height": 840, "scale": 1}
    browser(
        url,
        token,
        [
            {
                "name": "gold",
                "path": f"/projects/{project}/gold?column={columns['category']}",
                "see": f"{LABELLED}",
                **wide,
            },
            {
                "name": "arena",
                "path": f"/projects/{project}/arena/{arena}",
                "see": "large:14b",
                **wide,
            },
        ],
    )

    m4(client, url, token, project, machines)


def m4(
    client: httpx.Client, url: str, token: str, project: str, machines: dict[str, Machine]
) -> None:
    """The M4 pictures: an image column against the fake image server, run, and
    then the gallery of its pictures and the graph of the project's columns."""
    sd = LoopbackServer(FakeSdServer())
    sd_url = sd.start()
    try:
        host = checked(
            client.post(
                "/api/hosts",
                json={"name": "studio", "kind": "sd", "base_url": sd_url, "max_concurrency": 2},
            )
        )
        checked(client.post(f"/api/hosts/{host['id']}/probe"))
        checked(
            client.post(
                f"/api/projects/{project}/columns",
                json={
                    "name": "picture",
                    "prompt": "{message}",
                    "explain": False,
                    "extra": {
                        "image": {"model": SD_MODEL, "width": 512, "height": 512, "steps": 1}
                    },
                },
            )
        )
        for machine in machines.values():
            machine.delay = 0.05
        rows = len(tickets())
        checked(client.post(f"/api/projects/{project}/runs", json={"models": [RUN_MODEL]}))
        wait_for(
            "the pictures",
            lambda: checked(client.get(f"/api/images?project_id={project}"))["total"] >= rows,
        )
        browser(
            url,
            token,
            [
                {
                    "name": "gallery",
                    "path": f"/projects/{project}/gallery",
                    "see": "Row 1",
                    "width": 900,
                    "height": 640,
                    "scale": 1,
                },
                {
                    "name": "graph",
                    "path": f"/projects/{project}/columns/graph",
                    "see": "category",
                    "width": 900,
                    "height": 640,
                    "scale": 1,
                },
            ],
        )
    finally:
        sd.stop()


def main() -> int:
    if not (ROOT / "web" / "dist" / "index.html").is_file():
        raise SystemExit("build the web app first: make web-build")
    port = int(os.environ.get("ODT_SHOTS_PORT", "48800"))
    url = f"http://127.0.0.1:{port}"
    if answers(url):
        raise SystemExit(f"something already answers on {url}; set ODT_SHOTS_PORT")
    token = secrets.token_urlsafe(24)
    environment = {k: v for k, v in os.environ.items() if not k.startswith("ODT_")}
    IMAGES.mkdir(parents=True, exist_ok=True)

    machines = {name: Machine(seconds) for name, (_, seconds) in MACHINES.items()}
    servers = [LoopbackServer(machine) for machine in machines.values()]  # type: ignore[arg-type]
    with tempfile.TemporaryDirectory(prefix="odt-shots-") as data:
        environment |= {"ODT_DATA_DIR": data, "ODT_ADMIN_TOKEN": token}
        command = [sys.executable, "-m", "odt.cli", "serve", "--port", str(port)]
        app = subprocess.Popen(command, env=environment)
        try:
            wait_for("odt serve", lambda: app.poll() is None and answers(url), 60)
            headers = {"Authorization": f"Bearer {token}"}
            with httpx.Client(base_url=url, headers=headers, timeout=30) as client:
                for name, server in zip(machines, servers, strict=True):
                    host = {
                        "name": name,
                        "kind": "ollama",
                        "base_url": server.start(),
                        "max_concurrency": MACHINES[name][0],
                    }
                    host_id = checked(client.post("/api/hosts", json=host))["id"]
                    checked(client.post(f"/api/hosts/{host_id}/probe"))
                take(client, url, token, machines)
        finally:
            for machine in machines.values():
                machine.delay = 0.0
            app.terminate()
            app.wait(timeout=30)
            for server in servers:
                server.stop()

    pictures = sorted(IMAGES.glob("*.png"))
    if shutil.which("ffmpeg"):
        for path in pictures:
            shrink(path)
    for path in pictures:
        print(f"{path.relative_to(ROOT)}  {path.stat().st_size // 1000} kB")
    return 0


if __name__ == "__main__":
    sys.exit(main())
