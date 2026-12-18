import unittest
from unittest.mock import Mock, patch
import collections
import main
from main import payload_for, unpack_response, child_env, is_admin_record, VOICES

class Tests(unittest.TestCase):
    def test_sonna_available(self):
        self.assertIn('sonna', VOICES)
        self.assertIn('cove', VOICES)

    def test_agent_and_context(self):
        self.assertEqual(payload_for(" Hallo ", "conversation.openai_conversation", "abc"),
                         {"text":"Hallo","language":"de","agent_id":"conversation.openai_conversation","conversation_id":"abc"})
    def test_reject_empty_and_wrong_agent(self):
        for text, agent in [("", "conversation.foo"), ("hi", "light.foo"), ("x"*4001, "conversation.foo")]:
            with self.assertRaises(ValueError):
                payload_for(text, agent)
    def test_response(self):
        result = unpack_response({"response":{"speech":{"plain":{"speech":"23 Grad"}}},"conversation_id":"abc","continue_conversation":True})
        self.assertEqual(result["text"],"23 Grad")
        self.assertEqual(result["conversation_id"],"abc")
        self.assertTrue(result["continue_conversation"])
    def test_empty_response(self):
        with self.assertRaises(ValueError):
            unpack_response({})
    def test_admin_record(self):
        admin = {"id":"a","is_active":True,"group_ids":["system-admin"]}
        self.assertTrue(is_admin_record(admin,"a"))
        self.assertFalse(is_admin_record(admin,"b"))
        self.assertFalse(is_admin_record(dict(admin,is_active=False),"a"))
        self.assertFalse(is_admin_record(dict(admin,group_ids=["system-users"]),"a"))

    def test_child_env_no_credentials(self):
        for key in ["SUPERVISOR_TOKEN","OPENAI_API_KEY","CODEX_API_KEY"]:
            self.assertNotIn(key,child_env())

class LatencyTests(unittest.TestCase):
    def test_thread_preparation_single_use(self):
        broker = main.Broker.__new__(main.Broker)
        broker.prepared_thread = None
        broker.events = collections.deque()
        def call(method, params):
            if method == "thread/start":
                return {"thread": {"id": "empty-thread"}}
            self.assertEqual(method, "thread/realtime/start")
            self.assertEqual(params["threadId"], "empty-thread")
            broker.events.append({"method": "thread/realtime/sdp", "params": {"sdp": "answer"}})
        broker.call = Mock(side_effect=call)
        broker.prepare_thread()
        broker.prepare_thread()
        self.assertEqual(broker.call.call_count, 1)
        self.assertEqual(broker.start("offer", "sonna"), ("empty-thread", "answer"))
        self.assertEqual(broker.call.call_count, 2)
        self.assertIsNone(broker.prepared_thread)

    def test_local_scope(self):
        for text in ("Wie warm ist es im Wohnzimmer?", "Schalte das Licht im Wohnzimmer aus.", "Wie hoch ist die Temperatur in der Küche?"):
            self.assertTrue(main.simple_local_request(text), text)
        for text in ("Mach es aus", "Schalte das Licht im Wohnzimmer aus und die Heizung an", "Wenn ich gehe", "Schalte das Licht im Wohnzimmer nicht aus", "Erklär mir das Wetter"):
            self.assertFalse(main.simple_local_request(text), text)

    def test_local_success_keeps_agent_context(self):
        raw = {"response": {"response_type":"query_answer", "speech":{"plain":{"speech":"23 Grad"}}}, "conversation_id":"local"}
        with patch.object(main, "OPTIONS", {"agent_id":"conversation.openai_conversation"}), patch.object(main,"conversation_request",return_value=raw) as req, patch.object(main,"delegate") as fallback:
            result = main.delegate_echo("Wie warm ist es im Wohnzimmer?", "cloud-context")
            req.assert_called_once_with("Wie warm ist es im Wohnzimmer?", "conversation.home_assistant")
            fallback.assert_not_called()
            self.assertEqual(result["conversation_id"], "cloud-context")

    def test_only_no_match_falls_back(self):
        raw = {"response": {"response_type":"error", "data":{"code":"no_intent_match"}, "speech":{"plain":{"speech":"Nicht verstanden"}}}}
        with patch.object(main, "OPTIONS", {"agent_id":"conversation.openai_conversation"}), patch.object(main,"conversation_request",return_value=raw), patch.object(main,"delegate",return_value={"text":"OK"}) as fallback:
            self.assertEqual(main.delegate_echo("Schalte das Licht im Wohnzimmer aus", None), {"text":"OK"})
            fallback.assert_called_once()
            raw["response"]["data"]["code"] = "failed_to_handle"
            fallback.reset_mock()
            self.assertEqual(main.delegate_echo("Schalte das Licht im Wohnzimmer aus", None)["text"], "Nicht verstanden")
            fallback.assert_not_called()

    def test_uncertain_local_action_not_repeated(self):
        with patch.object(main, "OPTIONS", {"agent_id":"conversation.openai_conversation"}), patch.object(main,"conversation_request",side_effect=TimeoutError), patch.object(main,"delegate") as fallback:
            with self.assertRaises(TimeoutError):
                main.delegate_echo("Schalte das Licht im Wohnzimmer aus", None)
            fallback.assert_not_called()

if __name__ == "__main__":
    unittest.main()
