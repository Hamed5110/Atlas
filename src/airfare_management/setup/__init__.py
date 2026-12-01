"""Installer helper commands: config, database provisioning, health, diagnosis and repair.

Run by the Windows installer with the bundled runtime::

    runtime\\python\\python.exe -m airfare_management.setup <command> [options]

Every command appends to ``install_repair.log`` / ``install_repair.jsonl`` and exits with
the numeric part of its error code (``E304`` -> 304), or 0 on success.
"""
