# diane/tools/vault.py
"""
Vault multi-utilizador do Trataki.

Guarda em disco, sempre encriptado, tudo o que é sensível por utilizador
(hoje: cookies de sessão dos portais; no futuro: credenciais, se algum
portal vier a exigir preenchimento automático). Cada utilizador tem os
seus dados isolados por `user_id` — nunca há um ficheiro partilhado entre
utilizadores diferentes.

REGRA DE OURO: não existe chave-mestra por omissão. Se `TRATAKI_MASTER_KEY`
não estiver definida no ambiente, o vault recusa-se a arrancar — ao
contrário do vault de um só utilizador da Diane, que tinha um fallback
hardcoded ("vibe_default_2026"). Num sistema multi-utilizador isso seria
uma falha de segurança grave (todos os utilizadores partilhariam a mesma
chave por omissão, previsível e pública no código).
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
from pathlib import Path
from typing import Optional


class VaultConfigError(RuntimeError):
    """A variável de ambiente TRATAKI_MASTER_KEY não está definida."""


def _chave_mestra() -> bytes:
    secreta = os.getenv("TRATAKI_MASTER_KEY")
    if not secreta:
        raise VaultConfigError(
            "TRATAKI_MASTER_KEY não está definida no ambiente. Define uma "
            "chave forte (ex: `export TRATAKI_MASTER_KEY=$(openssl rand -base64 32)`) "
            "antes de correr o Trataki — não há valor por omissão de propósito."
        )
    hash_key = hashlib.sha256(secreta.encode()).digest()
    return base64.urlsafe_b64encode(hash_key)


def _fernet():
    from cryptography.fernet import Fernet
    return Fernet(_chave_mestra())


def guardar_cookies_utilizador(user_id: str, path: Path, cookies: list) -> None:
    """Encripta e grava as cookies de sessão de um utilizador em `path`."""
    f = _fernet()
    payload = json.dumps(cookies).encode()
    encriptado = f.encrypt(payload)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(encriptado)


def carregar_cookies_utilizador(user_id: str, path: Path) -> Optional[list]:
    """Lê e desencripta as cookies de sessão de um utilizador, se existirem."""
    if not path.exists():
        return None
    try:
        f = _fernet()
        payload = f.decrypt(path.read_bytes())
        return json.loads(payload.decode())
    except Exception:
        # Ficheiro corrompido, chave errada, ou formato antigo (JSON em
        # texto simples de uma versão pré-vault) — tratar como "sem sessão
        # guardada" em vez de rebentar a chamada.
        return None


def remover_utilizador(user_id: str, data_dir: Path) -> None:
    """Apaga todos os dados guardados (cookies, etc.) de um utilizador."""
    d = data_dir / user_id
    if not d.exists():
        return
    for ficheiro in d.iterdir():
        ficheiro.unlink()
    d.rmdir()
