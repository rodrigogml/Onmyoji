"""Operações MCP sob demanda da NFS-e Nacional."""

from __future__ import annotations

from datetime import date
from pathlib import Path

from jsonschema import Draft202012Validator

from ..artifacts import ArtifactPathError
from . import client
from .certificate import NfseError
from .documents import render_danfse, save_batch
from .vault import NfseVault


_VAULT = {"type": "string", "pattern": "^[A-Za-z0-9_-]{1,1024}$", "default": "default",
          "description": "Perfil KeePass que contém o certificado cadastrado no painel NFS-e."}
_PROFILE = {"type": "string", "pattern": "^[a-z0-9][a-z0-9_-]{0,39}$", "default": "default",
            "description": "Nome do perfil NFS-e dentro do cofre selecionado."}
_OPERATIONS = {
    "listar_perfis": ("Lista perfis NFS-e cadastrados no perfil KeePass escolhido.", {"perfil_keepass": _VAULT}, []),
    "primeiro_nsu": (
        "Localiza o primeiro NSU do contribuinte na data de disponibilização no ADN de Produção. "
        "Passe o campo apos_nsu retornado para nfse.baixar_lote para incluir o primeiro documento da data.",
        {"perfil_keepass": _VAULT, "perfil": _PROFILE,
         "data": {"type": "string", "pattern": "^[0-9]{4}-[0-9]{2}-[0-9]{2}$"}}, ["data"],
    ),
    "baixar_lote": (
        "Baixa um lote de XMLs de NFS-e emitidas, recebidas e eventos no ADN de Produção para o Work. "
        "O NSU informado é exclusivo. Use ultimo_nsu para buscar o próximo lote durante a consulta.",
        {"perfil_keepass": _VAULT, "perfil": _PROFILE,
         "apos_nsu": {"type": "integer", "minimum": 0, "maximum": client.MAX_NSU}}, ["apos_nsu"],
    ),
    "gerar_danfse": (
        "Gera localmente o DANFSe PDF de um XML de NFS-e nacional no Work e retorna o caminho para anexar.",
        {"xml": {"type": "string", "minLength": 1, "description": "Caminho absoluto do XML da nota."}}, ["xml"],
    ),
}


class NfseToolRegistry:
    """Expõe consultas de Produção com A1 do KeePass e arquivos limitados ao Work."""

    def __init__(self, root: Path) -> None:
        self.root = root

    def definitions(self) -> list[dict]:
        return [{"name": f"nfse.{name}", "description": description,
                 "input_schema": {"type": "object", "properties": properties,
                                  "required": required, "additionalProperties": False}}
                for name, (description, properties, required) in _OPERATIONS.items()]

    def call(self, name: str, arguments: dict) -> dict:
        schema = next((tool["input_schema"] for tool in self.definitions() if tool["name"] == name), None)
        if schema is None or not Draft202012Validator(schema).is_valid(arguments):
            raise NfseError("invalid_arguments", "Confira os argumentos da ferramenta NFS-e.")
        try:
            if name == "nfse.gerar_danfse":
                return render_danfse(self.root, arguments["xml"])
            vault = NfseVault(self.root)
            vault_profile = arguments.get("perfil_keepass", "default")
            if name == "nfse.listar_perfis":
                return {"perfis": vault.list_profiles(vault_profile)}
            if name == "nfse.primeiro_nsu":
                try:
                    generated_on = date.fromisoformat(arguments["data"])
                except ValueError:
                    raise NfseError("invalid_date", "Informe uma data válida no formato AAAA-MM-DD.") from None
                a1 = vault.certificate(arguments.get("perfil", "default"), vault_profile)
                nsu = client.first_nsu(a1, self.root, generated_on)
                if nsu is None:
                    return {"status": "sem_documentos", "data": generated_on.isoformat()}
                return {"status": "documentos_localizados", "data": generated_on.isoformat(),
                        "primeiro_nsu": nsu, "apos_nsu": nsu - 1}
            after_nsu = arguments["apos_nsu"]
            if type(after_nsu) is not int:
                raise NfseError("invalid_arguments", "Informe um NSU inteiro.")
            a1 = vault.certificate(arguments.get("perfil", "default"), vault_profile)
            return save_batch(self.root, client.fetch_batch(a1, self.root, after_nsu), after_nsu)
        except ArtifactPathError as error:
            raise NfseError("workspace_path", str(error)) from None
        except OSError:
            raise NfseError("local_io", "Não foi possível acessar os arquivos locais da consulta.") from None
