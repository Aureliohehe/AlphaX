"""Local HTTP acceptance tests for the workbench research Agent."""

from contextlib import ExitStack, contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory
from threading import Event, Thread
from time import monotonic, sleep
from urllib.error import HTTPError
from urllib.request import Request, urlopen
import unittest
from unittest.mock import patch

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "report" / "web"))
import execution
import research
from agent_sessions import AgentSessions, PREFIX
from server import RequestHandler


@contextmanager
def http_server(handler):
    with ThreadingHTTPServer(("127.0.0.1", 0), handler) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}"
        finally:
            server.shutdown()
            thread.join()


def tool_call(name, arguments):
    return {"finish_reason": "tool_calls", "delta": {"tool_calls": [{
        "index": 0, "id": name, "type": "function",
        "function": {"name": name, "arguments": json.dumps(arguments)},
    }]}}


def low_vol(window):
    return {"op": "negate", "input": {"op": "ts_std", "feature": "return_5d", "window": window}}


def completion(text):
    return {"finish_reason": "stop", "delta": {"content": text}}


class WorkbenchFixture:
    def __enter__(self):
        with ExitStack() as stack:
            self.root = Path(stack.enter_context(TemporaryDirectory()))
            self.store = self.root / "sessions"
            self.token = "fixture-workbench-token"
            self.user = "fixture-user"
            self.model_release = Event()
            self.evaluation_release = Event()
            self.evaluation_release.set()
            self.model_requests = []
            self.experiments = {}
            fixture = self

            class Provider(BaseHTTPRequestHandler):
                def log_message(self, *_args):
                    pass

                def frame(self, data):
                    self.wfile.write(b"data: " + json.dumps(data, ensure_ascii=False).encode() + b"\n\n")
                    self.wfile.flush()

                def do_POST(self):
                    payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                    fixture.model_requests.append(payload)
                    messages = payload["messages"]
                    user = max(index for index, message in enumerate(messages) if message["role"] == "user")
                    prompt = messages[user]["content"]
                    after = messages[user + 1:]
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream")
                    self.end_headers()
                    try:
                        if "暂停" in prompt:
                            self.frame({"choices": [{"delta": {"content": "已收到，正在研究…"}}]})
                            fixture.model_release.wait(10)
                            reply = completion("暂停后的回复")
                        elif "追问" in prompt:
                            if not after:
                                identifier = re.search(r"[0-9a-f]{64}", prompt)[0]
                                reply = tool_call("get_pair_evaluation", {"evaluation": {"id": identifier}})
                            else:
                                result = json.loads(after[-1]["content"])["result"]["result"]
                                reply = completion(f"原实验 {result['evaluation_id']}，配对样本 "
                                                   f"{result['horizons']['1d']['sample']['paired_rows']} 条。")
                        elif not after:
                            reply = tool_call("validate_expression", {"expression": low_vol(5)})
                        elif len(after) == 2:
                            window = 7 if "其他" in prompt else 5
                            reply = tool_call("submit_planned_pair_evaluation", {
                                "experiment": fixture.experiment_for_current_turn(window),
                                "control": low_vol(2), "variant": low_vol(window),
                            })
                        else:
                            reply = completion("候选对已登记，请运行配对评估。")
                        self.frame({"choices": [reply]})
                        self.wfile.write(b"data: [DONE]\n\n")
                    except OSError:
                        pass

            class Jobs(execution.Jobs):
                def run(self, entry, command, env, redactions, directory):
                    if entry["kind"] == "pair-evaluation":
                        fixture.evaluation_release.wait(10)
                    super().run(entry, command, env, redactions, directory)

            class Handler(RequestHandler):
                def log_message(self, *_args):
                    pass

            self.provider = stack.enter_context(http_server(Provider))
            self.panel = self.root / "panel.csv"
            calendar = self.root / "calendar.csv"
            dates = pd.bdate_range("2022-01-03", periods=26)
            dates.to_series(index=None).rename("date").to_csv(calendar, index=False)
            pd.DataFrame([
                {"date": day, "ticker": f"S{asset}", "return_5d": (.003 + asset * .001) * ((index % 5) - 2),
                 "label_end_1d": dates[index + 1] if index + 1 < len(dates) else pd.NaT,
                 "label_end_5d": dates[index + 5] if index + 5 < len(dates) else pd.NaT,
                 "target_open_close": asset / 100 if index + 1 < len(dates) else None,
                 "target_open_close_5d": asset / 100 if index + 5 < len(dates) else None}
                for index, day in enumerate(dates) for asset in range(6)
            ]).to_csv(self.panel, index=False)
            self.scope = {"market": "us", "universe": "低波测试", "train_start": str(dates[0].date()),
                          "train_end": str(dates[18].date()), "as_of": str(dates[22].date())}
            self.settings = research.Settings(self.root / "settings.json")
            self.settings.values.update(model="fixture", api_base=self.provider, panel=str(self.panel),
                                        calendar=str(calendar), train_start=self.scope["train_start"],
                                        initial_as_of=self.scope["as_of"])
            self.settings.api_key = "fake-credentials"
            stack.enter_context(patch.object(research, "OUTPUTS", self.root))
            self.jobs = Jobs()
            Handler.jobs, Handler.settings = self.jobs, self.settings
            Handler.agent_sessions = AgentSessions(self.store, self.settings, self.jobs,
                                                   token=self.token, user=self.user)
            self.handler = Handler
            self.origin = stack.enter_context(http_server(Handler))
            self.stack = stack.pop_all()
        return self

    def __exit__(self, *_exc):
        self.evaluation_release.set()
        self.model_release.set()
        self.handler.agent_sessions.shutdown()
        self.jobs.shutdown()
        self.stack.close()

    def req(self, path, payload=None, *, headers=None, auth=True):
        body = json.dumps(payload, ensure_ascii=False).encode() if payload is not None else None
        request_headers = {"Origin": self.origin, "Content-Type": "application/json", **(headers or {})}
        if auth:
            request_headers["Authorization"] = f"Bearer {self.token}"
        return urlopen(Request(self.origin + path, data=body, headers=request_headers), timeout=15)

    def get(self, path, payload=None, *, headers=None, auth=True):
        with self.req(path, payload, headers=headers, auth=auth) as response:
            return json.load(response)

    def create(self):
        session_id = self.get(PREFIX, self.scope)["session_id"]
        self.approve_plans(session_id)
        return PREFIX + "/" + session_id

    def approve_plans(self, session_id):
        sessions = self.handler.agent_sessions.sessions
        scope = sessions.session(session_id)["scope"]
        plans = {}
        for window in (5, 7):
            plan = {
                "title": f"工作台低波动窗口 {window}",
                "hypothesis": f"低波动窗口 {window} 改善训练期配对诊断。",
                "market": scope["market"],
                "universe": scope["universe"],
                "as_of": scope["as_of"],
                "train_start": scope["windows"]["train"][0],
                "train_end": scope["windows"]["train"][1],
                "prediction_horizons": ["1d", "5d"],
                "metrics": ["rank_ic", "rank_icir", "coverage", "turnover"],
                "primary_metric": {"horizon": "5d", "metric": "rank_ic", "role": "delta"},
                "control": low_vol(2),
                "variant": low_vol(window),
                "falsification_criteria": "5d delta rank IC <= 0.",
            }
            created = sessions.create_research_plan(session_id, plan)
            approved = sessions.approve_plan(created["id"], created["active_revision"])
            plans[window] = {
                "id": approved["id"],
                "revision": approved["active_revision"],
            }
        self.experiments[session_id] = plans

    def experiment_for_current_turn(self, window):
        sessions = self.handler.agent_sessions.sessions
        with sessions._db() as db:
            row = db.execute(
                "SELECT session_id FROM turns WHERE status='running' ORDER BY id DESC LIMIT 1",
            ).fetchone()
        if row is None or row["session_id"] not in self.experiments:
            raise RuntimeError("No running workbench session has approved plans")
        return self.experiments[row["session_id"]][window]

    def until(self, read, ready):
        deadline = monotonic() + 15
        while monotonic() < deadline:
            value = read()
            if ready(value):
                return value
            sleep(.05)
        raise AssertionError(f"Condition not reached: {value}")

    def observe_turn(self, path, request_id):
        return self.until(lambda: self.get(path), lambda state: any(
            turn["request_id"] == request_id and turn["status"] != "running" for turn in state["turns"]
        ))


def events(response):
    event = {}
    for raw_line in response:
        line = raw_line.decode().strip()
        if ": " in line:
            key, value = line.split(": ", 1)
            event[key] = value
        elif not line and event:
            yield event
            event = {}


class WorkbenchAgentTests(unittest.TestCase):
    def test_pair_is_user_started_and_survives_reload_restart_and_repeated_requests(self):
        with WorkbenchFixture() as web:
            session = web.create()
            payload = {"request_id": "first", "prompt": "比较低波窗口"}
            web.get(session + "/turns", payload)
            with web.req(session + "/events?request_id=first") as stream:
                records = list(events(stream))
            self.assertEqual(records[-1]["event"], "end")
            state = web.get(session)
            first = state["turns"][0]
            self.assertEqual(first["status"], "completed")
            self.assertEqual(web.get(session + "/turns", payload)["id"], first["id"])
            evaluation = state["evaluations"][0]
            self.assertEqual(evaluation["status"], "queued")
            self.assertEqual(evaluation["pair"]["variant"], low_vol(5))
            self.assertFalse(web.jobs.history())
            endpoint = session + "/evaluations/" + evaluation["evaluation_id"]
            web.evaluation_release.clear()
            job = web.get(endpoint, {})
            self.assertEqual(web.get(endpoint, {})["id"], job["id"])
            self.assertEqual(web.get(session)["evaluations"][0]["job"]["id"], job["id"])
            web.evaluation_release.set()
            completed = web.until(lambda: web.get(session), lambda state: state["evaluations"][0]["status"] == "completed")
            result = completed["evaluations"][0]["result"]
            with web.req(endpoint + "/result") as response:
                self.assertIn("attachment", response.headers["Content-Disposition"])
                self.assertEqual(json.load(response), result)
            self.assertEqual(web.get(endpoint, {})["result"], result)
            self.assertEqual(sum(entry["kind"] == "pair-evaluation" for entry in web.jobs.history()), 1)

            web.handler.agent_sessions = AgentSessions(web.store, web.settings, web.jobs,
                                                       token=web.token, user=web.user)
            self.assertEqual(web.get(session)["evaluations"][0]["result"], result)
            followup = {"request_id": "follow-up", "prompt": "追问实验 " + result["evaluation_id"]}
            web.get(session + "/turns", followup)
            state = web.observe_turn(session, "follow-up")
            self.assertIn(f"配对样本 {result['horizons']['1d']['sample']['paired_rows']} 条", state["turns"][-1]["answer"])
            self.assertNotIn("fake-credentials", json.dumps(state))
            web.model_release.set()

    def test_missing_evaluation_artifact_does_not_hide_other_evaluations_or_branches(self):
        with WorkbenchFixture() as web:
            session = web.create()
            web.get(session + "/turns", {"request_id": "first", "prompt": "比较低波窗口"})
            web.observe_turn(session, "first")
            web.get(session + "/turns", {"request_id": "second", "prompt": "比较其他窗口"})
            queued = web.observe_turn(session, "second")["evaluations"]
            self.assertEqual(len(queued), 2)
            for evaluation in queued:
                identifier = evaluation["evaluation_id"]
                web.get(session + "/evaluations/" + identifier, {})
                web.until(
                    lambda: web.get(session),
                    lambda state: any(item["evaluation_id"] == identifier and item["status"] == "completed"
                                      for item in state["evaluations"]),
                )
                web.until(lambda: web.jobs.history(),
                          lambda history: not any(entry["status"] == "running" for entry in history))
            completed = web.get(session)
            first, second = completed["evaluations"]
            self.assertEqual({first["status"], second["status"]}, {"completed"})
            session_id = session.rsplit("/", 1)[1]
            artifact = web.store / "sessions" / session_id / "evaluations" / first["evaluation_id"] / "result.json"
            artifact.unlink()

            detail = web.get(session)
            first_view, second_view = detail["evaluations"]
            self.assertEqual((first_view["status"], first_view["result"], first_view["reason"]),
                             ("unavailable", None, "Published evaluation artifact is missing"))
            self.assertEqual((second_view["status"], second_view["result"]), ("completed", second["result"]))

            branch = web.get(session + "/branches", {"from_turn_id": detail["turns"][0]["id"], "name": "派生"})["id"]
            branch_detail = web.get(session + "?branch=" + branch)
            self.assertEqual([item["status"] for item in branch_detail["evaluations"]], ["unavailable", "completed"])
            self.assertEqual(branch_detail["turns"][0]["id"], detail["turns"][0]["id"])

            with web.req(session + "/evaluations/" + second["evaluation_id"] + "/result") as response:
                self.assertEqual(json.load(response), second["result"])
            with self.assertRaises(HTTPError) as error:
                web.req(session + "/evaluations/" + first["evaluation_id"] + "/result")
            self.assertEqual(error.exception.code, 400)
            self.assertIn("Published evaluation artifact is missing", error.exception.read().decode("utf-8"))

    def test_stream_cursor_and_cancellation_survive_disconnect(self):
        with WorkbenchFixture() as web:
            session = web.create()
            web.get(session + "/turns", {"request_id": "pause", "prompt": "暂停测试"})
            url = session + "/events?request_id=pause"
            seen = []
            with web.req(url) as stream:
                for event in events(stream):
                    if "id" in event:
                        seen.append(int(event["id"]))
                    if event.get("event") == "activity" and json.loads(event["data"])["draft"]:
                        break
            self.assertTrue(seen)
            self.assertEqual(web.get(session + "/cancel", {"request_id": "pause"}), {"cancel_requested": True})
            self.assertTrue(web.get(session)["activity"]["cancel_requested"])
            web.model_release.set()
            with web.req(url, headers={"Last-Event-ID": str(seen[-1])}) as stream:
                remaining = list(events(stream))
            self.assertTrue(all(int(event["id"]) > seen[-1] for event in remaining if "id" in event))
            self.assertEqual(json.loads(remaining[-1]["data"])["status"], "cancelled")

    def test_credentials_artifact_ownership_origin_and_fingerprint(self):
        with WorkbenchFixture() as web:
            session, other = web.create(), web.create()
            with self.assertRaises(HTTPError) as error:
                web.req(session + "/turns", {"request_id": "other", "prompt": "Test"},
                        headers={"Origin": "https://example.test"})
            self.assertEqual(error.exception.code, 403)
            web.settings.api_key = None
            with patch.dict("os.environ", {"ALPHAX_LLM_API_KEY": ""}):
                self.assertIn("密钥", web.get(session)["credential_issue"])
                with self.assertRaises(HTTPError) as error:
                    web.get(session + "/turns", {"request_id": "nokey", "prompt": "Test"})
                self.assertEqual(error.exception.code, 409)
            web.settings.api_key = "fake-credentials"
            web.settings.values["api_base"] = "http://127.0.0.1:2"
            self.assertIn("端点", web.get(session)["credential_issue"])
            with self.assertRaises(HTTPError) as error:
                web.get(session + "/turns", {"request_id": "wrong-base", "prompt": "Test"})
            self.assertEqual(error.exception.code, 409)
            self.assertFalse(web.model_requests)
            web.settings.values["api_base"] = web.provider
            web.get(session + "/turns", {"request_id": "next", "prompt": "其他候选"})
            queued = web.observe_turn(session, "next")["evaluations"][0]
            endpoint = "/evaluations/" + queued["evaluation_id"]
            with self.assertRaises(HTTPError) as error:
                web.get(other + endpoint + "/result")
            self.assertEqual(error.exception.code, 404)
            with web.panel.open("a") as file:
                file.write("\n")
            web.get(session + endpoint, {})
            diagnosed = web.until(lambda: web.get(session), lambda state: state["evaluations"][0]["status"] == "failed")
            self.assertIn("fingerprint changed", diagnosed["evaluations"][0]["reason"])

    def test_restart_marks_a_previously_unfinished_turn_interrupted(self):
        def stopped(*_args):
            raise SystemExit("simulated process exit")

        with WorkbenchFixture() as web:
            session = web.create()
            coordinator = web.handler.agent_sessions
            with self.assertRaises(SystemExit):
                coordinator.sessions.send(session.rsplit("/", 1)[1], "stale", "尚未完成", model=stopped)
            web.handler.agent_sessions = AgentSessions(web.store, web.settings, web.jobs,
                                                       token=web.token, user=web.user)
            with web.req(session + "/events?request_id=stale") as stream:
                records = list(events(stream))
            self.assertEqual(json.loads(records[-1]["data"])["status"], "interrupted")
            self.assertEqual(web.get(session)["turns"][0]["status"], "interrupted")

    def test_workbench_session_operations_require_verified_user(self):
        with WorkbenchFixture() as web:
            for path, payload in ((PREFIX, None), (PREFIX + "/" + "0" * 32, None)):
                with self.subTest(path=path):
                    with self.assertRaises(HTTPError) as raised:
                        web.get(path, payload, auth=False)
                    self.assertEqual(raised.exception.code, 401)
            session = web.create()
            for path, payload in (
                (session, None),
                (session + "/turns", {"request_id": "unauthorized", "prompt": "不应创建"}),
                (session + "/cancel", {"request_id": "unauthorized"}),
                (session + "/branches", {"from_turn_id": 1, "name": "不应创建"}),
            ):
                with self.subTest(path=path):
                    with self.assertRaises(HTTPError) as raised:
                        web.get(path, payload, auth=False)
                    self.assertEqual(raised.exception.code, 401)
            with self.assertRaises(HTTPError) as raised:
                web.req(session + "/events?request_id=unauthorized", auth=False)
            self.assertEqual(raised.exception.code, 401)
            self.assertEqual(web.get(session)["turns"], [])
            self.assertEqual(web.handler.agent_sessions.sessions.branches(session.rsplit("/", 1)[1])[0]["id"], "main")
            self.assertEqual(len(web.handler.agent_sessions.sessions.branches(session.rsplit("/", 1)[1])), 1)

            with self.assertRaises(HTTPError) as raised:
                web.get("/api/auth", {"token": "wrong-token"}, auth=False)
            self.assertEqual(raised.exception.code, 401)
            with web.req("/api/auth", {"token": web.token}, auth=False) as response:
                self.assertEqual(response.status, 200)
                cookie = response.headers["Set-Cookie"]
                logged_in = json.load(response)
            self.assertIn("HttpOnly", cookie)
            self.assertIn("SameSite=Strict", cookie)
            self.assertTrue(cookie.startswith("alphax_workbench_session="))
            self.assertEqual(logged_in, {"authenticated": True, "user": web.user})
            cookie_pair = cookie.split(";", 1)[0]

            state = web.get(session, auth=False, headers={"Cookie": cookie_pair})
            self.assertEqual(state["id"], session.rsplit("/", 1)[1])
            created = web.get(PREFIX, web.scope, auth=False, headers={"Cookie": cookie_pair})
            self.assertIn("session_id", created)
            web.get(session + "/turns", {"request_id": "cookie-turn", "prompt": "比较低波窗口"},
                    auth=False, headers={"Cookie": cookie_pair})
            with web.req(session + "/events?request_id=cookie-turn", auth=False,
                         headers={"Cookie": cookie_pair}) as stream:
                records = list(events(stream))
            self.assertEqual(json.loads(records[-1]["data"])["status"], "completed")
            self.assertEqual(web.get(session, auth=False, headers={"Cookie": cookie_pair})["turns"][-1]["status"],
                             "completed")
            with web.req("/api/auth/logout", {}, auth=False, headers={"Cookie": cookie_pair}) as response:
                self.assertIn("Max-Age=0", response.headers["Set-Cookie"])
                self.assertEqual(json.load(response), {"authenticated": False})
            with self.assertRaises(HTTPError) as raised:
                web.get("/api/auth", auth=False, headers={"Cookie": cookie_pair})
            self.assertEqual(raised.exception.code, 401)

            old = web.handler.agent_sessions
            web.handler.agent_sessions = AgentSessions(web.store, web.settings, web.jobs,
                                                        token="rotated-token", user=web.user)
            try:
                for headers in ({"Cookie": cookie_pair},
                                {"Authorization": f"Bearer {web.token}"}):
                    with self.subTest(headers=headers):
                        with self.assertRaises(HTTPError) as raised:
                            web.get(session, auth=False, headers=headers)
                        self.assertEqual(raised.exception.code, 401)
                self.assertEqual(web.get(session, auth=False,
                                         headers={"Authorization": "Bearer rotated-token"})["id"],
                                 session.rsplit("/", 1)[1])
            finally:
                web.handler.agent_sessions = old

    def test_branch_requests_restore_only_their_own_history(self):
        with WorkbenchFixture() as web:
            session = web.create()
            web.get(session + "/turns", {"request_id": "root", "prompt": "公共低波假设"})
            root = web.observe_turn(session, "root")["turns"][0]["id"]
            a = web.get(session + "/branches", {"from_turn_id": root, "name": "窗口 20"})["id"]
            b = web.get(session + "/branches", {"from_turn_id": root, "name": "窗口 40"})["id"]
            for branch, request_id, prompt in [(a, "a", "试验窗口 20"), (b, "b", "试验窗口 40")]:
                web.get(session + "/turns", {"request_id": request_id, "prompt": prompt, "branch_id": branch})
                with web.req(session + f"/events?request_id={request_id}&branch={branch}") as stream:
                    self.assertEqual(json.loads(list(events(stream))[-1]["data"])["status"], "completed")
            web.handler.agent_sessions = AgentSessions(web.store, web.settings, web.jobs,
                                                       token=web.token, user=web.user)
            self.assertEqual([turn["request_id"] for turn in web.get(session + f"?branch={a}")["turns"]], ["root", "a"])
            self.assertEqual([turn["request_id"] for turn in web.get(session + f"?branch={b}")["turns"]], ["root", "b"])
            self.assertEqual(len(web.get(session + f"?branch={b}")["evaluations"]), 1)
            with self.assertRaises(HTTPError) as error:
                web.req(session + f"/events?request_id=a&branch={b}")
            self.assertEqual(error.exception.code, 404)
