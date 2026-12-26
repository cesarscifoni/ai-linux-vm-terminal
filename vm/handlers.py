"""
Handlers das tools MCP para VirtualBox e terminal da VM.
"""

import json
import re
from typing import Dict, Any, Optional, Tuple
from vm import config
from vm.vbox import get_vm_state, start_vm, list_vms
from vm.ssh_client import check_ssh_port_open, wait_for_ssh, execute_ssh_command
from vm.session_manager import get_persistent_session

_SAFE_USER_RE = re.compile(r"^[A-Za-z0-9._][A-Za-z0-9._-]{0,63}$")


def _has_path_traversal(path_value: str) -> bool:
    """Detecta segmentos '..' em caminhos POSIX ou Windows e bytes nulos."""
    if "\x00" in path_value:
        return True
    normalized = path_value.replace("\\", "/")
    return ".." in normalized.split("/")


def _validate_ssh_target(
    args: Dict[str, Any],
    *,
    include_auth_fields: bool = True,
) -> Tuple[Optional[Dict[str, Any]], Optional[Dict[str, Any]]]:
    """
    Valida parâmetros de destino SSH vindos de chamadas MCP/LLM.

    - Por padrão (ALLOW_CUSTOM_SSH_TARGET=false), rejeita qualquer override de
      host, port, user ou key_path diferente dos defaults configurados no servidor.
    - Quando ALLOW_CUSTOM_SSH_TARGET=true, ainda exige host em ALLOWED_VM_HOSTS,
      port inteiro em 1..65535, user seguro e ausência de '..' em key_path.
    """
    default_host = config.DEFAULT_VM_HOST
    default_port = config.DEFAULT_VM_SSH_PORT
    default_user = config.DEFAULT_VM_USER
    default_key = config.DEFAULT_SSH_KEY_PATH
    allow_custom = bool(config.ALLOW_CUSTOM_SSH_TARGET)
    allowed_hosts = tuple(h.strip().lower() for h in config.ALLOWED_VM_HOSTS if h.strip())

    raw_host = args.get("host")
    raw_port = args.get("port")
    raw_user = args.get("user") if include_auth_fields else None
    raw_key = args.get("key_path") if include_auth_fields else None

    host = default_host if (raw_host is None or raw_host == "") else raw_host
    port = default_port if (raw_port is None or raw_port == "") else raw_port
    user = default_user if (raw_user is None or raw_user == "") else raw_user
    key_path = default_key if (raw_key is None or raw_key == "") else raw_key

    if not isinstance(host, str) or not host.strip():
        return None, {"success": False, "error": "Parâmetro 'host' inválido: deve ser uma string não vazia."}
    host = host.strip()

    if isinstance(port, bool) or not isinstance(port, int) or not (1 <= port <= 65535):
        return None, {"success": False, "error": "Parâmetro 'port' inválido: deve ser um inteiro entre 1 e 65535."}

    if not isinstance(user, str) or not user.strip():
        return None, {"success": False, "error": "Parâmetro 'user' inválido: deve ser uma string não vazia."}
    user = user.strip()

    if not isinstance(key_path, str):
        return None, {"success": False, "error": "Parâmetro 'key_path' inválido: deve ser uma string."}
    key_path = key_path.strip()

    # Sempre rejeita caracteres de controle / option injection / path traversal
    if host.startswith("-") or any(ch.isspace() for ch in host):
        return None, {"success": False, "error": "Parâmetro 'host' inválido."}
    if include_auth_fields:
        if not _SAFE_USER_RE.match(user):
            return None, {"success": False, "error": "Parâmetro 'user' inválido: contém caracteres não permitidos."}
        if key_path and _has_path_traversal(key_path):
            return None, {"success": False, "error": "Parâmetro 'key_path' rejeitado: path traversal ('..') não é permitido."}

    rejected_overrides = []
    if host.lower() != default_host.strip().lower():
        rejected_overrides.append("host")
    if port != default_port:
        rejected_overrides.append("port")
    if include_auth_fields:
        if user != default_user:
            rejected_overrides.append("user")
        if key_path != default_key:
            rejected_overrides.append("key_path")

    if not allow_custom and rejected_overrides:
        return None, {
            "success": False,
            "error": (
                "Overrides de destino SSH estão bloqueados por padrão "
                "(ALLOW_CUSTOM_SSH_TARGET=false). Use os defaults configurados no servidor "
                "ou habilite ALLOW_CUSTOM_SSH_TARGET=true com ALLOWED_VM_HOSTS restrito."
            ),
            "rejected_fields": rejected_overrides,
        }

    if host.lower() not in allowed_hosts:
        return None, {
            "success": False,
            "error": f"Host '{host}' não está na allowlist ALLOWED_VM_HOSTS.",
            "rejected_fields": ["host"],
        }

    return {
        "host": host,
        "port": port,
        "user": user,
        "key_path": key_path,
    }, None


def tool_vm_status(args: Dict[str, Any]) -> str:
    """Verifica o estado da VM configurada ou informada."""
    target, err = _validate_ssh_target(args, include_auth_fields=True)
    if err:
        return json.dumps(err, indent=2, ensure_ascii=False)

    vm_name = args.get("vm_name") or config.DEFAULT_VM_NAME
    result = get_vm_state(vm_name)

    # Se a VM existe, verifica se o SSH responde no host/porta validados
    if result.get("exists"):
        ssh_online = check_ssh_port_open(target["host"], target["port"], timeout=1.0)
        result["ssh_accessible"] = ssh_online
        result["ssh_host"] = target["host"]
        result["ssh_port"] = target["port"]
    else:
        # Lista as VMs existentes para ajudar o usuário se errou o nome
        available = list_vms()
        result["registered_vms"] = [v["name"] for v in available]

    return json.dumps(result, indent=2, ensure_ascii=False)


def tool_vm_start(args: Dict[str, Any]) -> str:
    """
    Inicia a VM se estiver desligada e aguarda até o SSH estar pronto.
    """
    target, err = _validate_ssh_target(args, include_auth_fields=False)
    if err:
        return json.dumps(err, indent=2, ensure_ascii=False)

    vm_name = args.get("vm_name") or config.DEFAULT_VM_NAME
    host = target["host"]
    port = target["port"]
    wait_ssh = args.get("wait_ssh", True)

    current_state = get_vm_state(vm_name)
    if not current_state.get("exists"):
        available = list_vms()
        return json.dumps({
            "success": False,
            "error": f"VM '{vm_name}' não existe no VirtualBox.",
            "registered_vms": [v["name"] for v in available]
        }, indent=2, ensure_ascii=False)

    state = current_state.get("state")
    if state == "running":
        ssh_ready = check_ssh_port_open(host, port)
        return json.dumps({
            "success": True,
            "message": f"VM '{vm_name}' já está em execução.",
            "state": "running",
            "ssh_ready": ssh_ready
        }, indent=2, ensure_ascii=False)

    # Inicia a VM
    start_res = start_vm(vm_name, headless=True)
    if not start_res.get("success"):
        return json.dumps(start_res, indent=2, ensure_ascii=False)

    if not wait_ssh:
        return json.dumps({
            "success": True,
            "message": f"VM '{vm_name}' foi disparada. Não aguardou SSH.",
            "state": "starting"
        }, indent=2, ensure_ascii=False)

    # Aguarda SSH ficar pronto
    ssh_ready = wait_for_ssh(host, port, max_wait_seconds=config.VM_BOOT_TIMEOUT_SECONDS)

    return json.dumps({
        "success": ssh_ready,
        "message": f"VM '{vm_name}' ligada e SSH pronto para conexões." if ssh_ready else f"VM ligada, mas o SSH na porta {port} não respondeu a tempo ({config.VM_BOOT_TIMEOUT_SECONDS}s).",
        "state": "running",
        "ssh_ready": ssh_ready
    }, indent=2, ensure_ascii=False)


def tool_vm_terminal(args: Dict[str, Any]) -> str:
    """
    Executa um comando remotamente na VM Linux via SSH.
    Preserva contexto de diretório e variáveis em modo persistente.
    """
    command = args.get("command")
    if not command:
        return json.dumps({
            "success": False,
            "error": "Parâmetro 'command' é obrigatório."
        }, indent=2, ensure_ascii=False)

    target, err = _validate_ssh_target(args, include_auth_fields=True)
    if err:
        err_payload = {
            "command": command,
            "stdout": "",
            "stderr": err["error"],
            "exit_code": -1,
            "duration_ms": 0,
            **err,
        }
        return json.dumps(err_payload, indent=2, ensure_ascii=False)

    host = target["host"]
    port = target["port"]
    user = target["user"]
    key_path = target["key_path"]
    raw_timeout = args.get("timeout")
    timeout = config.CMD_TIMEOUT_SECONDS if raw_timeout is None else int(raw_timeout)
    persistent = args.get("persistent", True)

    if persistent:
        try:
            session = get_persistent_session(
                user=user,
                host=host,
                port=port,
                key_path=key_path,
            )
            result = session.run_command(command, timeout=timeout)
            return json.dumps(result, indent=2, ensure_ascii=False)
        except Exception:
            # Fallback transparente para o modo stateless se falhar a criação da sessão interativa
            pass

    # Modo stateless (execução direta isolada)
    result = execute_ssh_command(
        remote_command=command,
        user=user,
        host=host,
        port=port,
        key_path=key_path,
        timeout=timeout,
    )
    return json.dumps(result, indent=2, ensure_ascii=False)
