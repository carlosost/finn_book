"""Drive the app through the real HTTP callback endpoint, as the browser does."""

import json
from typing import Any

HOST = "127.0.0.1:8050"
ORIGIN = f"http://{HOST}"


def walk(node: Any):
    if isinstance(node, dict):
        yield node
        for value in node.values():
            yield from walk(value)
    elif isinstance(node, list):
        for value in node:
            yield from walk(value)


class Client:
    def __init__(self, app):
        self.app = app
        self.http = app.server.test_client()
        self.deps = self.get("/_dash-dependencies").get_json()

    def get(self, path, host=HOST):
        return self.http.get(path, headers={"Host": host})

    def stores(self):
        layout = self.get("/_dash-layout").get_json()
        return {
            n["props"]["id"]: n["props"].get("data")
            for n in walk(layout)
            if n.get("type") == "Store" and isinstance(n.get("props"), dict)
        }

    @staticmethod
    def _split(output):
        if output.startswith(".."):
            return [
                dict(zip(("id", "property"), part.rsplit(".", 1), strict=True)) for part in output[2:-2].split("...")
            ]
        component, prop = output.rsplit(".", 1)
        return dict(zip(("id", "property"), (component, prop), strict=True))

    def callback(self, trigger: str, output: str):
        component, prop = trigger.rsplit(".", 1)
        found = [
            d
            for d in self.deps
            if output in d["output"] and any(i["id"] == component and i["property"] == prop for i in d["inputs"])
        ]
        assert len(found) == 1, (trigger, output, len(found))
        return found[0]

    def fire(self, trigger: str, output: str, values: dict[str, Any], *, headers=None, content_type="application/json"):
        dep = self.callback(trigger, output)

        def fill(items):
            return [{**i, "value": values.get(f"{i['id']}.{i['property']}")} for i in items]

        body = {
            "output": dep["output"],
            "outputs": self._split(dep["output"]),
            "inputs": fill(dep["inputs"]),
            "state": fill(dep["state"]),
            "changedPropIds": [trigger],
        }
        sent = {"Host": HOST, "Origin": ORIGIN} if headers is None else headers
        return self.http.post("/_dash-update-component", data=json.dumps(body), headers=sent, content_type=content_type)

    @staticmethod
    def updates(response) -> dict[str, Any]:
        if response.status_code == 204:
            return {}
        assert response.status_code == 200, response.status_code
        result = response.get_json()["response"]
        return {f"{cid.split('@')[0]}.{prop.split('@')[0]}": v for cid, ps in result.items() for prop, v in ps.items()}
