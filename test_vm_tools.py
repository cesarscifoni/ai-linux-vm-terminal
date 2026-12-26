"""
Suíte de testes automatizados para as ferramentas da VM Linux:
- vm_status
- vm_start
- vm_terminal (tratamento de erros, timeouts, limites de segurança e formato JSON)
- Guardrails de destino SSH (allowlist de hosts, bloqueio de overrides, path traversal)
"""

import unittest
from unittest.mock import patch
import json
import os
import sys

# Insere a pasta do MCP no sys.path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from vm import config
from vm.vbox import list_vms
from vm.handlers import tool_vm_status, tool_vm_start, tool_vm_terminal
from vm.config import MAX_CMD_LENGTH


class TestVMMCPIntegration(unittest.TestCase):

    def test_list_vms_finds_virtualbox(self):
        """Verifica se a integração com o VirtualBox está respondendo sem erros."""
        vms = list_vms()
        self.assertIsInstance(vms, list)

    def test_vm_status_inexistent(self):
        """Valida comportamento e retorno ao consultar VM inexistente."""
        raw_res = tool_vm_status({"vm_name": "VM_QUE_NAO_EXISTE_TESTE"})
        data = json.loads(raw_res)
        self.assertFalse(data.get("exists"))
        self.assertEqual(data.get("state"), "not_found")
        self.assertIn("registered_vms", data)

    def test_vm_status_existing_or_fallback(self):
        """Valida retorno dinâmico de status sem depender de nomes locais específicos."""
        vms = list_vms()
        vm_name = vms[0]["name"] if vms else "Ubuntu-Lab"
        raw_res = tool_vm_status({"vm_name": vm_name})
        data = json.loads(raw_res)
        self.assertIn("state", data)
        self.assertIn("exists", data)

    def test_vm_start_inexistent(self):
        """Valida que vm_start rejeita VM inexistente com mensagem amigável."""
        raw_res = tool_vm_start({"vm_name": "VM_FANTASMA", "wait_ssh": False})
        data = json.loads(raw_res)
        self.assertFalse(data.get("success"))
        self.assertIn("não existe", data.get("error"))

    def test_vm_terminal_missing_command(self):
        """Valida que comando vazio retorna erro."""
        raw_res = tool_vm_terminal({})
        data = json.loads(raw_res)
        self.assertIn("error", data)

    def test_vm_terminal_security_max_command_length(self):
        """Valida que comandos excessivamente longos são rejeitados por segurança."""
        huge_cmd = "a" * (MAX_CMD_LENGTH + 50)
        raw_res = tool_vm_terminal({"command": huge_cmd})
        data = json.loads(raw_res)
        self.assertIn("Comando rejeitado", data.get("stderr"))
        self.assertEqual(data.get("exit_code"), -1)

    def test_vm_terminal_connection_refused_handling(self):
        """Valida que falha de rede/porta fechada não quebra o MCP e retorna JSON estruturado."""
        with patch.object(config, "ALLOW_CUSTOM_SSH_TARGET", True):
            raw_res = tool_vm_terminal({
                "command": "uname -a",
                "host": "127.0.0.1",
                "port": 54321,  # Porta improvável de estar aberta
                "timeout": 3,
                "persistent": False
            })
        data = json.loads(raw_res)
        self.assertEqual(data.get("command"), "uname -a")
        self.assertNotEqual(data.get("exit_code"), 0)
        self.assertIsInstance(data.get("duration_ms"), int)


class TestSSHGuardrails(unittest.TestCase):

    def test_vm_terminal_rejects_overrides_by_default(self):
        """Com ALLOW_CUSTOM_SSH_TARGET=False, rejeita overrides de host/port/user/key_path."""
        with patch.object(config, "ALLOW_CUSTOM_SSH_TARGET", False):
            raw_res = tool_vm_terminal({
                "command": "id",
                "host": "10.0.0.99",
                "port": 22,
                "user": "root",
                "key_path": "/tmp/id_ed25519",
                "persistent": False,
            })
        data = json.loads(raw_res)
        self.assertFalse(data.get("success"))
        self.assertEqual(data.get("exit_code"), -1)
        self.assertCountEqual(data.get("rejected_fields", []), ["host", "port", "user", "key_path"])

    def test_vm_terminal_allows_matching_defaults_when_locked(self):
        """Com ALLOW_CUSTOM_SSH_TARGET=False, aceita argumentos iguais aos defaults do servidor."""
        mock_result = {"command": "id", "stdout": "ok", "stderr": "", "exit_code": 0, "duration_ms": 5}
        with patch.object(config, "ALLOW_CUSTOM_SSH_TARGET", False), \
             patch("vm.handlers.execute_ssh_command", return_value=mock_result) as mock_exec:
            raw_res = tool_vm_terminal({
                "command": "id",
                "host": config.DEFAULT_VM_HOST,
                "port": config.DEFAULT_VM_SSH_PORT,
                "user": config.DEFAULT_VM_USER,
                "key_path": config.DEFAULT_SSH_KEY_PATH,
                "persistent": False,
            })
        data = json.loads(raw_res)
        self.assertEqual(data.get("exit_code"), 0)
        mock_exec.assert_called_once()

    def test_vm_terminal_rejects_host_outside_allowlist_even_when_enabled(self):
        """Mesmo com ALLOW_CUSTOM_SSH_TARGET=True, bloqueia hosts fora de ALLOWED_VM_HOSTS."""
        with patch.object(config, "ALLOW_CUSTOM_SSH_TARGET", True), \
             patch.object(config, "ALLOWED_VM_HOSTS", ("127.0.0.1", "localhost")):
            raw_res = tool_vm_terminal({
                "command": "whoami",
                "host": "192.0.2.10",
                "persistent": False,
            })
        data = json.loads(raw_res)
        self.assertFalse(data.get("success"))
        self.assertEqual(data.get("rejected_fields"), ["host"])

    def test_vm_terminal_rejects_invalid_port(self):
        """Rejeita portas fora de 1..65535, strings e booleanos."""
        with patch.object(config, "ALLOW_CUSTOM_SSH_TARGET", True):
            for bad_port in (0, -1, 65536, "2222", True):
                raw_res = tool_vm_terminal({
                    "command": "whoami",
                    "port": bad_port,
                    "persistent": False,
                })
                data = json.loads(raw_res)
                self.assertFalse(data.get("success"), f"Expected port {bad_port!r} to be rejected")
                self.assertEqual(data.get("exit_code"), -1)

    def test_vm_terminal_rejects_key_path_traversal(self):
        """Rejeita path traversal '..' em key_path (POSIX e Windows)."""
        with patch.object(config, "ALLOW_CUSTOM_SSH_TARGET", True):
            for bad_key in ("../id_rsa", r"..\..\secret\key", "/home/user/../root/id_rsa"):
                raw_res = tool_vm_terminal({
                    "command": "whoami",
                    "key_path": bad_key,
                    "persistent": False,
                })
                data = json.loads(raw_res)
                self.assertFalse(data.get("success"), f"Expected key_path {bad_key!r} to be rejected")
                self.assertIn("path traversal", data.get("error", "").lower())

    def test_vm_terminal_rejects_unsafe_user(self):
        """Rejeita usernames que possam causar injeção de opções OpenSSH."""
        with patch.object(config, "ALLOW_CUSTOM_SSH_TARGET", True):
            for bad_user in ("-oProxyCommand=id", "user name", "a@b"):
                raw_res = tool_vm_terminal({
                    "command": "whoami",
                    "user": bad_user,
                    "persistent": False,
                })
                data = json.loads(raw_res)
                self.assertFalse(data.get("success"), f"Expected user {bad_user!r} to be rejected")

    def test_vm_status_uses_validated_host_and_port(self):
        """Garante que tool_vm_status testa host/port validados em vez de sempre usar os defaults."""
        fake_state = {"vm": "Test-VM", "exists": True, "state": "running"}
        with patch.object(config, "ALLOW_CUSTOM_SSH_TARGET", True), \
             patch.object(config, "ALLOWED_VM_HOSTS", ("127.0.0.1", "localhost")), \
             patch("vm.handlers.get_vm_state", return_value=fake_state), \
             patch("vm.handlers.check_ssh_port_open", return_value=True) as mock_check:
            raw_res = tool_vm_status({
                "vm_name": "Test-VM",
                "host": "localhost",
                "port": 2229,
            })
        data = json.loads(raw_res)
        mock_check.assert_called_once_with("localhost", 2229, timeout=1.0)
        self.assertTrue(data.get("ssh_accessible"))
        self.assertEqual(data.get("ssh_host"), "localhost")
        self.assertEqual(data.get("ssh_port"), 2229)

    def test_vm_status_rejects_custom_host_by_default(self):
        """Com ALLOW_CUSTOM_SSH_TARGET=False, tool_vm_status rejeita host/port diferentes do default."""
        with patch.object(config, "ALLOW_CUSTOM_SSH_TARGET", False):
            raw_res = tool_vm_status({
                "vm_name": "Test-VM",
                "host": "localhost",
                "port": 2229,
            })
        data = json.loads(raw_res)
        self.assertFalse(data.get("success"))
        self.assertCountEqual(data.get("rejected_fields", []), ["host", "port"])

    def test_vm_start_rejects_custom_host_by_default(self):
        """Com ALLOW_CUSTOM_SSH_TARGET=False, tool_vm_start rejeita host/port diferentes do default."""
        with patch.object(config, "ALLOW_CUSTOM_SSH_TARGET", False):
            raw_res = tool_vm_start({
                "vm_name": "Test-VM",
                "host": "10.0.0.2",
                "port": 22,
            })
        data = json.loads(raw_res)
        self.assertFalse(data.get("success"))
        self.assertCountEqual(data.get("rejected_fields", []), ["host", "port"])


if __name__ == "__main__":
    unittest.main()
