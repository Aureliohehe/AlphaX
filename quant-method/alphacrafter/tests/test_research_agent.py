"""Offline tests through the real streaming adapter and research entry point."""

from datetime import date
from io import BytesIO
import json
from threading import Event
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError

from alphax.agent_model import ChatCompletionsModel
from alphax.factor_dsl import parse_expression
from alphax.research_agent import Message, ResearchContext, RunLimits, run_agent


class FragmentedResponse(BytesIO):
    def read1(self, size=-1):
        return super().read1(min(size, 13))


def response(*chunks, done=True):
    frames = [b": keepalive\r\n\r\n"]
    frames.extend(b"data: " + json.dumps(chunk, ensure_ascii=False).encode() + b"\r\n\r\n" for chunk in chunks)
    if done:
        frames.append(b"data: [DONE]\r\n\r\n")
    return FragmentedResponse(b"".join(frames))


def chunk(delta=None, finish=None, usage=None):
    return {"choices": [{"index": 0, "delta": delta or {}, "finish_reason": finish}], "usage": usage}


def tool_fragment(index, *, identifier=None, name=None, arguments=None):
    fragment = {"index": index, "function": {}}
    if identifier is not None:
        fragment.update(id=identifier, type="function")
    if name is not None:
        fragment["function"]["name"] = name
    if arguments is not None:
        fragment["function"]["arguments"] = arguments
    return fragment


def call(identifier, name, arguments, index=0):
    return tool_fragment(index, identifier=identifier, name=name, arguments=arguments)


def tool_response(*calls):
    return response(chunk({"tool_calls": calls}, finish="tool_calls"))


class ResearchAgentTests(unittest.TestCase):
    def setUp(self):
        self.context = ResearchContext(date(2022, 12, 30), ("return_5d", "volatility_20d"))
        self.history = (Message("user", "用现有字段提出一个低波因子。"),)
        self.model = ChatCompletionsModel.deepseek("deepseek-flash", "fixture-secret", "https://example.invalid/v1")
        self.events = []
        mock = patch("alphax.agent_model.urlopen")
        self.urlopen = mock.start()
        self.addCleanup(mock.stop)

    def run_turn(self, **options):
        return run_agent(self.model, self.history, self.context, on_event=self.events.append, **options)

    def request(self, index):
        return self.urlopen.call_args_list[index].args[0]

    def outbound(self, index):
        return json.loads(self.request(index).data)

    def test_streams_text_and_reports_usage(self):
        self.urlopen.return_value = response(
            chunk({"content": "低波"}), chunk({"content": "假设"}),
            chunk(finish="stop"), {"choices": [], "usage": {"total_tokens": 34}},
        )
        result = self.run_turn()
        self.assertEqual((result.status, result.answer, result.model_calls, result.tool_calls),
                         ("completed", "低波假设", 1, 0))
        self.assertEqual([event.data["text"] for event in self.events if event.kind == "text_delta"],
                         ["低波", "假设"])
        self.assertEqual(next(event.data["usage"] for event in self.events if event.kind == "model_finished"),
                         {"total_tokens": 34})
        self.assertEqual(self.events[-1].kind, "run_finished")
        self.assertEqual(self.request(0).full_url, "https://example.invalid/v1/chat/completions")
        self.assertEqual(self.request(0).get_header("Authorization"), "Bearer fixture-secret")
        self.assertEqual(self.outbound(0)["thinking"], {"type": "disabled"})
        self.assertEqual(self.outbound(0)["tool_choice"], "auto")
        self.assertNotIn("fixture-secret", repr((self.model, self.events, result)))
        self.assertLessEqual(self.urlopen.call_args.kwargs["timeout"], 15)

    def test_tool_error_is_returned_and_model_repairs_low_volatility_expression(self):
        corrected = {"op": "negate", "input": {"op": "ts_std", "feature": "return_5d", "window": 20}}
        bad = {"op": "ts_std", "feature": "future_return", "window": 20}
        arguments = json.dumps({"expression": bad})
        self.urlopen.side_effect = [
            response(
                chunk({"tool_calls": [call("bad", "validate_", arguments[:22])]}),
                chunk({"tool_calls": [tool_fragment(0, name="expression", arguments=arguments[22:])]}),
                chunk(finish="tool_calls"),
            ),
            tool_response(call("features", "list_features", "{}")),
            tool_response(call("fixed", "validate_expression", json.dumps({"expression": corrected}))),
            response(chunk({"content": "用收益率的负滚动标准差表示低波。"}, finish="stop")),
        ]
        result = self.run_turn()
        after_error = self.outbound(1)["messages"]
        self.assertEqual(after_error[-2]["tool_calls"][0]["function"]["arguments"], arguments)
        self.assertEqual(after_error[-1]["tool_call_id"], "bad")
        failure = json.loads(after_error[-1]["content"])
        self.assertEqual(failure["error"]["code"], "invalid_arguments")
        self.assertIn("future_return", failure["error"]["message"])
        fields = json.loads(self.outbound(2)["messages"][-1]["content"])["result"]
        self.assertEqual(fields, {"as_of": "2022-12-30", "features": list(self.context.features)})
        evidence = self.outbound(3)["messages"][-1]
        self.assertEqual(evidence["tool_call_id"], "fixed")
        validated = json.loads(evidence["content"])["result"]
        self.assertEqual(validated["expression"], parse_expression(corrected, fields["features"]))
        self.assertEqual(validated["features"], ["return_5d"])
        self.assertEqual((result.status, result.model_calls, result.tool_calls), ("completed", 4, 3))

    def test_batch_follows_tool_index_and_returns_paired_error_results(self):
        self.urlopen.side_effect = [
            tool_response(
                call("later", "validate_expression", "{broken", index=1),
                call("first", "unknown_function", "{}", index=0),
            ),
            response(chunk({"content": "工具执行失败。"}, finish="stop")),
        ]
        result = self.run_turn()
        self.assertEqual(result.status, "completed")
        outbound = self.outbound(1)["messages"]
        self.assertEqual([message["tool_call_id"] for message in outbound[-2:]], ["first", "later"])
        self.assertEqual([json.loads(message["content"])["error"]["code"] for message in outbound[-2:]],
                         ["unknown_tool", "invalid_arguments"])
        self.assertEqual([event.data["id"] for event in self.events if event.kind == "tool_started"],
                         ["first", "later"])

    def test_followup_reuses_completed_history_with_generic_endpoint(self):
        self.model = ChatCompletionsModel("compatible-model", "https://example.invalid/v1", "fixture-secret")
        self.urlopen.side_effect = [
            tool_response(call("features", "list_features", "{}")),
            response(chunk({"content": "可用字段已确认。"}, finish="stop")),
            response(chunk({"content": "可以检验波动率。"}, finish="stop")),
        ]
        first = self.run_turn()
        question = Message("user", "可以检验什么？")
        second = run_agent(self.model, (*first.messages, question), self.context)
        self.assertEqual(second.answer, "可以检验波动率。")
        payload = self.outbound(2)
        self.assertNotIn("thinking", payload)
        self.assertEqual([message["role"] for message in payload["messages"]],
                         ["system", "user", "assistant", "tool", "assistant", "user"])
        self.assertEqual(payload["messages"][3]["tool_call_id"], "features")

    def test_incomplete_or_truncated_model_output_cannot_execute_a_tool(self):
        for reason, done in (("tool_calls", False), ("length", True)):
            with self.subTest(reason=reason, done=done):
                stream = response(chunk({"tool_calls": [call("one", "list_features", "{}")]}, finish=reason),
                                  done=done)
                self.urlopen.return_value = stream
                result = self.run_turn()
                self.assertEqual((result.status, result.tool_calls, result.answer), ("failed", 0, None))
                self.assertEqual(result.messages, self.history)
                self.assertTrue(stream.closed)

    def test_cancel_during_stream_closes_response_and_discards_partial_reply(self):
        stopped = Event()
        stream = response(chunk({"content": "partial"}), chunk(finish="stop"))
        self.urlopen.return_value = stream

        def cancel_on_delta(event):
            self.events.append(event)
            if event.kind == "text_delta":
                stopped.set()

        result = run_agent(self.model, self.history, self.context, is_cancelled=stopped.is_set,
                           on_event=cancel_on_delta)
        self.assertEqual((result.status, result.messages), ("cancelled", self.history))
        self.assertTrue(stream.closed)
        self.assertEqual(self.events[-1].data["status"], "cancelled")

    def test_cancel_before_tool_leaves_history_without_an_unpaired_call(self):
        stopped = Event()
        self.urlopen.return_value = tool_response(call("one", "list_features", "{}"))

        def cancel_before_tool(event):
            if event.kind == "tool_started":
                stopped.set()

        result = run_agent(self.model, self.history, self.context, is_cancelled=stopped.is_set,
                           on_event=cancel_before_tool)
        self.assertEqual((result.status, result.tool_calls, result.messages), ("cancelled", 0, self.history))

    def test_transport_timeout_and_deadline_have_explicit_terminal_status(self):
        self.urlopen.side_effect = URLError(TimeoutError("idle"))
        self.assertEqual(self.run_turn().status, "timed_out")
        self.urlopen.reset_mock()
        with patch("alphax.research_agent.monotonic", side_effect=[10.0, 71.0]):
            result = self.run_turn()
        self.assertEqual((result.status, result.model_calls), ("timed_out", 0))
        self.urlopen.assert_not_called()

    def test_provider_error_does_not_publish_response_body(self):
        self.urlopen.side_effect = HTTPError("https://example.invalid", 401, "fixture-secret", {},
                                            BytesIO(b"fixture-secret"))
        result = self.run_turn()
        self.assertEqual(result.status, "failed")
        self.assertEqual(result.reason, "Model endpoint returned HTTP 401")
        self.assertNotIn("fixture-secret", repr(self.events))

    def test_call_budgets_stop_before_executing_batch(self):
        for limits, reason in (
            (RunLimits(model_calls=1), "Model call budget exhausted"),
            (RunLimits(tool_calls=1), "Tool call budget exhausted"),
        ):
            with self.subTest(limits=limits):
                self.urlopen.return_value = tool_response(
                    call("one", "list_features", "{}"), call("two", "list_features", "{}", index=1),
                )
                result = self.run_turn(limits=limits)
                self.assertEqual((result.status, result.reason, result.model_calls, result.tool_calls),
                                 ("budget_exhausted", reason, 1, 0))
                self.assertEqual(result.messages, self.history)

    def test_reserves_a_text_reply_at_either_budget_limit(self):
        for limits in (RunLimits(model_calls=2), RunLimits(tool_calls=1)):
            with self.subTest(limits=limits):
                self.urlopen.reset_mock()
                self.urlopen.side_effect = [
                    tool_response(call("features", "list_features", "{}")),
                    response(chunk({"content": "可用字段已确认。"}, finish="stop")),
                ]
                result = self.run_turn(limits=limits)
                self.assertEqual((result.status, result.answer, result.model_calls, result.tool_calls),
                                 ("completed", "可用字段已确认。", 2, 1))
                final_request = self.outbound(1)
                self.assertNotIn("tools", final_request)
                self.assertNotIn("tool_choice", final_request)
                self.assertEqual(final_request["messages"][-1]["tool_call_id"], "features")
                self.assertIn("without calling tools", final_request["messages"][0]["content"])
