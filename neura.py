# This file is part of NeuraSelf-UwU.
# Copyright (c) 2025-Present Routo
#
# NeuraSelf-UwU is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# You should have received a copy of the GNU General Public License
# along with NeuraSelf-UwU. If not, see <https://www.gnu.org/licenses/>.


"""
Author: Routo
NeuraSelf-UwU - https://github.com/routo-loop/neura-self
"""

import sys
import os

if sys.stdout.encoding != 'utf-8':
    try:
        sys.stdout.reconfigure(encoding='utf-8')
    except Exception:
        pass
import subprocess
import asyncio
import random
import json
import threading
import time
from rich.console import Console
from rich.align import Align

sys.path.append(os.path.dirname(os.path.abspath(__file__)))

from neura_engines.setup_engine import NeuraSetupEngine
from core import deepsleep_manager as deepsleep
from core.bot import NeuraBot
from dashboard.app import app as flask_app
import core.state as state
from modules.file_logger import init_session_logger, write_log_event
from modules.webhook_manager import (
    begin_fleet_startup,
    emit_system_startup_webhook,
    mark_fleet_ready,
    shutdown_shared_webhook_senders,
)
from utils import proxy_manager

console = Console()
engine = NeuraSetupEngine()

if not engine.environment_healthy():
    console.print("[yellow]Environment not healthy – running setup...[/yellow]")
    if not engine.run_full_setup(force_bootstrap=True):
        console.print("[red]Setup failed. Please run 'python neura_setup.py' manually.[/red]")
        sys.exit(1)
    console.print("[green]Setup complete. Restarting...[/green]")
    os.execv(sys.executable, [sys.executable] + sys.argv)

def show_banner():
    from neuraself_ascii import neura_ascii
    neura_ascii.show_banner('main')

def detect_platform():
    if "TERMUX_VERSION" in os.environ or "com.termux" in os.environ.get("PREFIX", ""):
        platform = "Mobile (Termux)"
        is_termux = True
    elif sys.platform.startswith("linux"):
        platform = "Linux (Server/Desktop)"
        is_termux = False
    elif sys.platform == "darwin":
        platform = "MacOS"
        is_termux = False
    elif os.name == "nt":
        platform = "PC (Windows)"
        is_termux = False
    else:
        platform = f"Unknown ({sys.platform})"
        is_termux = False
    console.print(f"[bold green]Detected Platform: {platform}[/bold green]")
    return is_termux

def run_dashboard():
    flask_app.run(host='0.0.0.0', port=8000, debug=False, use_reloader=False)

async def main():
    os.chdir(os.path.dirname(os.path.abspath(__file__)))
    session_log_dir = init_session_logger()
    write_log_event(
        "SYS",
        f"Session logger initialized at {session_log_dir}",
        account="System",
        category="SYS",
    )
    while True:
        show_banner()
        is_termux = detect_platform()
        state.load_account_stats()
        # Migrate per-account webhook configs on startup
        engine._migrate_all_per_account_configs()
        console.print(f"[cyan]Config Directory:[/cyan] {state.CONFIG_DIR}")
        console.print(f"[cyan]Session Logs:[/cyan] {session_log_dir}")
        console.print(f"[cyan]Accounts File:[/cyan] {os.path.join(state.CONFIG_DIR, 'accounts.json')}\n")
        console.print("\n[bold cyan]1.[/bold cyan] Start NeuraSelf")
        console.print("[bold cyan]2.[/bold cyan] Manage Accounts")
        console.print("[bold cyan]3.[/bold cyan] Exit")
        from rich.prompt import Prompt
        choice = Prompt.ask("\nSelect option", choices=["1", "2", "3"], default="1")
        if choice == "2":
            import neura_setup
            await neura_setup.account_manager()
            continue
        elif choice == "3":
            console.print("\n[yellow]Shutting down. See you next time![/yellow]")
            sys.exit(0)
        try:
            acc_path = os.path.join(state.CONFIG_DIR, 'accounts.json')
            with open(acc_path, 'r') as f:
                acc_data = json.load(f)
                accounts = [a for a in acc_data.get('accounts', []) if a.get('enabled', True)]
        except:
            accounts = []
        if not accounts:
            console.print("[bold red]No active accounts? Add some in the Account Manager (Option 2).[/bold red]")
            time.sleep(2)
            continue
        import utils.history_tracker as ht
        ht.start_session()
        dashboard_thread = threading.Thread(target=run_dashboard, daemon=True)
        dashboard_thread.start()
        console.print(f"[bold yellow]Initializing {len(accounts)} accounts...[/bold yellow]")
        from core.defaults import get_advanced
        from utils.config_migrator import migrate_config_directory

        try:
            migrate_config_directory(state.CONFIG_DIR)
        except Exception:
            pass

        full_settings = {}
        try:
            settings_path = os.path.join(state.CONFIG_DIR, 'global_settings.json')
            if os.path.exists(settings_path):
                with open(settings_path, 'r', encoding='utf-8') as sf:
                    full_settings = json.load(sf)
        except Exception:
            full_settings = {}

        try:
            wave_size = max(1, int(get_advanced(full_settings, 'wave_size', 10)))
        except (TypeError, ValueError):
            wave_size = 10

        raw_wave_delay = get_advanced(full_settings, 'wave_delay', [3.0, 6.0])
        if isinstance(raw_wave_delay, (list, tuple)) and len(raw_wave_delay) >= 2:
            wave_delay_min, wave_delay_max = float(raw_wave_delay[0]), float(raw_wave_delay[1])
        else:
            wave_delay_min, wave_delay_max = 3.0, 6.0

        raw_stagger = get_advanced(full_settings, 'stagger_delay', [1.5, 3.5])
        if isinstance(raw_stagger, (list, tuple)) and len(raw_stagger) >= 2:
            stagger_min, stagger_max = float(raw_stagger[0]), float(raw_stagger[1])
        else:
            stagger_min, stagger_max = 1.5, 3.5

        valid_accounts = []
        for acc in accounts:
            token = acc.get('token')
            if not token or "YOUR_TOKEN_HERE" in token or "PLACEHOLDER" in token:
                continue
            valid_channels = []
            for ch in (acc.get('channels') or []):
                if ch and "YOUR_CHANNEL_ID_HERE" not in str(ch) and "PLACEHOLDER" not in str(ch):
                    valid_channels.append(ch)
            valid_accounts.append((acc, token, valid_channels))

        # DEPRECATED: fleet webhook registry removed in favor of real-time event webhooks

        bots = []
        bot_tasks = []
        total_valid = len(valid_accounts)

        def _make_task_done_handler(acc_label: str):
            def _on_done(task: asyncio.Task) -> None:
                if task.cancelled():
                    return
                exc = task.exception()
                if exc is not None:
                    import traceback
                    from modules.file_logger import redact_secrets
                    tb_str = redact_secrets("".join(traceback.format_exception(type(exc), exc, exc.__traceback__)))
                    err_summary = redact_secrets(f"{type(exc).__name__}: {exc}")
                    console.print(f"[bold red][ERR] Account task '{acc_label}' crashed: {err_summary}[/bold red]")
                    console.print(tb_str, style="red", markup=False)
                    write_log_event(
                        "ERROR",
                        f"[ERR] Account task '{acc_label}' crashed\n{tb_str}",
                        account=acc_label,
                        category="EXCEPTION",
                    )
            return _on_done

        begin_fleet_startup()
        ds_cfg = (
            full_settings.get("deepsleep")
            or (full_settings.get("stealth") or {}).get("deepsleep")
            or (full_settings.get("advanced_overrides") or {}).get("deepsleep")
        )
        deepsleep.start(ds_cfg)

        for wave_start in range(0, total_valid, wave_size):
            wave = valid_accounts[wave_start:wave_start + wave_size]
            for offset, (acc, token, valid_channels) in enumerate(wave):
                account_index = wave_start + offset
                acc_name = acc.get('name') or f"Account {account_index + 1}"
                try:
                    if account_index > 0 and offset > 0:
                        delay = random.uniform(stagger_min, stagger_max)
                        console.print(f"[dim]Waiting {delay:.1f}s for next account...[/dim]")
                        await asyncio.sleep(delay)
                    proxy_url, proxy_auth, proxy_label = proxy_manager.resolve_account_proxy(acc)
                    bot = NeuraBot(
                        token=token,
                        channels=valid_channels,
                        proxy_url=proxy_url,
                        proxy_auth=proxy_auth,
                        proxy_label=proxy_label,
                        account_index=account_index,
                        account_name=acc_name,
                    )
                    state.bot_instances.append(bot)
                    bots.append(bot)
                    # Real-time webhooks now handled per-bot via response_handler
                    task = asyncio.create_task(bot.run_bot(), name=f"bot:{acc_name}")
                    task.add_done_callback(_make_task_done_handler(acc_name))
                    bot_tasks.append(task)
                    console.print(f"[green]Starting Account {account_index+1}/{total_valid} ({acc_name})[/green]")
                except Exception as e:
                    import traceback
                    from modules.file_logger import redact_secrets
                    tb_str = redact_secrets(traceback.format_exc())
                    console.print(f"[bold red][ERR] Failed to initialize Account {account_index+1} ({acc_name}): {redact_secrets(str(e))}[/bold red]")
                    console.print(tb_str, style="red", markup=False)
                    write_log_event(
                        "ERROR",
                        f"[ERR] Failed to initialize Account {account_index+1} ({acc_name})\n{tb_str}",
                        account=acc_name,
                        category="EXCEPTION",
                    )
                    continue
            if wave_start + wave_size < total_valid:
                w_delay = random.uniform(wave_delay_min, wave_delay_max)
                console.print(f"[dim]Wave complete. Waiting {w_delay:.1f}s before next wave...[/dim]")
                await asyncio.sleep(w_delay)
        mark_fleet_ready()
        try:
            await emit_system_startup_webhook(bots, full_settings)
        except Exception as exc:
            console.print(f"[yellow][Webhook] Startup alert error: {exc}[/yellow]")
        console.print("[bold green]All accounts are now connecting in background...[/bold green]")
        
        try:
            while True:
                await asyncio.sleep(60)
        finally:
            # Graceful shutdown: flush pending CRITICAL/HIGH webhooks from all bots & shared sender
            console.print("[yellow]Flushing pending webhook alerts...[/yellow]")
            for bot in bots:
                wh_mgr = getattr(bot, "webhook_manager", None)
                if wh_mgr and hasattr(wh_mgr, "close"):
                    try:
                        await wh_mgr.close(timeout=8.0)
                    except Exception as e:
                        console.print(f"[red]Webhook cleanup error ({bot.username}): {e}[/red]")
            shutdown_shared_webhook_senders(timeout=8.0)
            deepsleep.stop()
        break

if __name__ == "__main__":
    try:
        asyncio.run(main())
    except (KeyboardInterrupt, SystemExit):
        pass
    finally:
        try:
            import utils.history_tracker as ht
            ht.end_session()
            state.save_account_stats()
            console.print("\n[bold yellow][!] Systems shut down. History saved.[/bold yellow]")
        except Exception:
            pass