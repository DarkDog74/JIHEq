from __future__ import annotations

import unittest
from unittest.mock import Mock, patch

from audit_rules.topology_support import recognize_topology
from core.model_client import chat_with_images


class TopologyOutputLimitTests(unittest.TestCase):
    def _request(self, replies, **kwargs):
        config = {
            "base_url": "https://model.invalid/v1",
            "api_key": "test-key",
            "model": "test-model",
            "timeout_seconds": 30,
        }
        responses = []
        for reply in replies:
            response = Mock(status_code=200, headers={})
            response.json.return_value = {
                "choices": [{"message": {"content": reply}}]
            }
            responses.append(response)
        with (
            patch("core.model_client.load_model_config", return_value=config),
            patch("core.model_client.post_json", side_effect=responses) as post,
            patch("core.model_client.time.sleep"),
        ):
            if kwargs:
                chat_with_images("test", [], **kwargs)
            else:
                payload, _ = recognize_topology([])
                self.assertEqual(payload, {"节点": []})
        return [call.kwargs["json"] for call in post.call_args_list]

    def test_topology_request_omits_output_limits(self):
        for request in self._request(['{"节点": []}']):
            for key in ("max_tokens", "max_completion_tokens", "max_output_tokens"):
                self.assertNotIn(key, request)

    def test_empty_reply_retry_preserves_unlimited_request(self):
        requests = self._request(["", '{"节点": []}'])
        self.assertEqual(len(requests), 2)
        for request in requests:
            self.assertNotIn("max_tokens", request)

    def test_other_image_calls_keep_explicit_limit(self):
        requests = self._request(["OK"], max_tokens=768)
        self.assertEqual(requests[0]["max_tokens"], 768)
