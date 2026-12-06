"""Comandos locais de administração dos hosts da aplicação."""
from __future__ import annotations

from dataclasses import asdict
import json
import sys

from .catalog import PublicHostCatalog, SERVICES
from .cloudflare import read_tunnel_inventory
from .exception import PublicHostError
from .migration import apply_import, preview_import


def register(subparsers) -> None:
    command = subparsers.add_parser("public-hosts", help="Cadastra e consulta endereços de acesso da aplicação")
    actions = command.add_subparsers(dest="public_hosts_action", required=True)
    actions.add_parser("list", help="Lista hosts, vínculos e revisão do catálogo")
    actions.add_parser("tunnel-routes", help="Lista as rotas de túnel cadastradas localmente")
    actions.add_parser("inspect", help="Consulta um host e sua pendência local").add_argument("alias")
    save = actions.add_parser("save", help="Cadastra um host direto ou vinculado a um túnel")
    save.add_argument("alias", help="Identificador do host. Para um vínculo, use o próprio alias do túnel.")
    save.add_argument("--revision", required=True, type=int)
    access = save.add_mutually_exclusive_group(required=True)
    access.add_argument("--origin")
    access.add_argument("--tunnel")
    save.add_argument("--route", help="Hostname da rota quando o túnel tem várias rotas")
    for action in ("set-default", "set-override"):
        binding = actions.add_parser(action)
        binding.add_argument("service", choices=SERVICES)
        if action == "set-override":
            binding.add_argument("item")
        binding.add_argument("--revision", required=True, type=int)
        choice = binding.add_mutually_exclusive_group(required=True)
        choice.add_argument("--host")
        choice.add_argument("--clear", action="store_true")
    resolve = actions.add_parser("resolve", help="Consulta a escolha configurada de um serviço ou item")
    resolve.add_argument("service", choices=SERVICES)
    resolve.add_argument("--item")
    actions.add_parser("preview-import", help="Prepara a importação local dos endereços existentes")
    apply = actions.add_parser("apply-import", help="Aplica uma prévia confirmada de importação")
    apply.add_argument("--preview-id", required=True)
    apply.add_argument("--confirm", action="store_true")


def _run(catalog: PublicHostCatalog, args) -> dict:
    action = args.public_hosts_action
    if action == "list":
        return catalog.read()
    if action == "tunnel-routes":
        inventory = read_tunnel_inventory(catalog.root)
        return {"revision": inventory.revision, "routes": [asdict(route) for route in inventory.routes]}
    if action == "inspect":
        return catalog.inspect(args.alias)
    if action == "save":
        return catalog.save(args.alias, args.revision, origin=args.origin, tunnel=args.tunnel, route=args.route)
    if action in {"set-default", "set-override"}:
        return catalog.bind(args.service, args.revision, host=args.host, item=getattr(args, "item", None))
    if action == "resolve":
        return catalog.resolve(args.service, args.item)
    if action == "preview-import":
        return preview_import(catalog)
    return apply_import(catalog, args.preview_id, confirm=args.confirm)


def run(root, args) -> int:
    try:
        result = _run(PublicHostCatalog(root), args)
    except PublicHostError as error:
        print(json.dumps({"error": {"code": error.code, "message": str(error)}}, ensure_ascii=False), file=sys.stderr)
        return 2
    print(json.dumps(result, ensure_ascii=False))
    return 0
