"""Extrai os contratos de entrada com Bearer de um OpenAPI Vintém local.

O gerador usa PyYAML. O MCP instalado lê apenas o JSON resultante.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

import yaml


OUTPUT = Path(__file__).resolve().parents[1] / "src" / "onmyoji_daemon" / "mcp" / "vintem" / "api_inputs.json"
METADATA = {"title", "examples", "example", "x-fontes", "x-contrato"}


def extract(raw: bytes) -> dict:
    api = yaml.safe_load(raw)
    components = api["components"]
    schemas = components["schemas"]
    used = {}

    def adapt(node):
        if isinstance(node, list):
            return [adapt(item) for item in node]
        if not isinstance(node, dict):
            return node
        result = {}
        for key, value in node.items():
            if key in METADATA:
                continue
            if key == "$ref":
                name = value.removeprefix("#/components/schemas/")
                if name not in used:
                    used[name] = {}
                    used[name] = adapt(schemas[name])
                result[key] = "#/$defs/" + name
            elif key == "properties":
                result[key] = {name: adapt(schema) for name, schema in value.items()}
            else:
                result[key] = adapt(value)
        return result

    routes = {}
    for path, methods in api["paths"].items():
        for method, operation in methods.items():
            if not isinstance(operation, dict) or not operation.get("operationId"):
                continue
            if not any("TokenIntegracao" in scheme for scheme in operation.get("security", api["security"])):
                continue
            inputs = {}
            parameters = [components["parameters"][item["$ref"].split("/")[-1]] if "$ref" in item else item
                          for item in operation.get("parameters", [])]
            query = [parameter for parameter in parameters if parameter["in"] == "query"]
            if query:
                inputs["query"] = {}
                for parameter in query:
                    schema = dict(parameter["schema"])
                    if "description" in parameter:
                        schema["description"] = parameter["description"]
                    inputs["query"][parameter["name"]] = adapt(schema)
            if required := [parameter["name"] for parameter in query if parameter.get("required")]:
                inputs["required_query"] = required
            for content_type, body in operation.get("requestBody", {}).get("content", {}).items():
                inputs["body"] = adapt(body["schema"])
                inputs["content_type"] = content_type
            if bodies := operation.get("x-corpos-por-tipo"):
                inputs["body_by_type"] = {name: adapt({"$ref": reference}) for name, reference in bodies.items()}
            routes.setdefault(Path(path).stem, {})[method.upper()] = inputs
    return {"version": api["info"]["version"], "sha256": hashlib.sha256(raw).hexdigest(), "routes": routes,
            "$defs": dict(sorted(used.items()))}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("openapi", type=Path)
    parser.add_argument("--output", type=Path, default=OUTPUT)
    args = parser.parse_args()
    content = json.dumps(extract(args.openapi.read_bytes()), ensure_ascii=False, indent=2)
    args.output.write_text(content + "\n", encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
