"""A scripted stand-in for the model, answering real HTTP requests from the OpenAI SDK."""
import json

import httpx2 as httpx

from patchgate.agent import ModelConfig


def call(name, **args):
    return {"name": name, "arguments": args if isinstance(args, str) else json.dumps(args)}


class FakeModel:
    """Each turn is a list of tool calls, a plain string, an HTTP status, or a function of the messages so far."""

    def __init__(self, *turns, usage=(1000, 100)):
        self.turns, self.usage, self.requests = list(turns), usage, []

    def handle(self, request):
        body = json.loads(request.content)
        self.requests.append(body)
        turn = self.turns.pop(0) if self.turns else "I have nothing to add."
        if callable(turn):
            turn = turn(body["messages"])
        if isinstance(turn, int):
            return httpx.Response(turn, json={"error": {"message": f"status {turn}"}})
        message = {"role": "assistant", "content": turn if isinstance(turn, str) else None}
        if isinstance(turn, list):
            message["tool_calls"] = [{"id": f"c{len(self.requests)}_{i}", "type": "function", "function": f}
                                     for i, f in enumerate(turn)]
        return httpx.Response(200, json={
            "id": "x", "object": "chat.completion", "created": 0, "model": body["model"],
            "choices": [{"index": 0, "finish_reason": "stop", "message": message}],
            "usage": {"prompt_tokens": self.usage[0], "completion_tokens": self.usage[1],
                      "total_tokens": sum(self.usage)}})

    def config(self, **changes):
        settings = {"base_url": "https://model.invalid/v1", "api_key": "test-key", "model": "glm-5.2",
                    "max_retries": 0, "http_client": httpx.Client(transport=httpx.MockTransport(self.handle))}
        return ModelConfig(**{**settings, **changes})

    @property
    def tool_results(self):
        return [m["content"] for m in self.requests[-1]["messages"] if m["role"] == "tool"]
