from __future__ import annotations

import os
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from corrections_store import CorrectionStore, infer_replacement_from_text_edit, parse_replacement_expression
from history_store import HistoryStore


APP_BG = "#f7f5f1"
SIDEBAR_BG = "#f1efea"
CARD_BG = "#ffffff"
CARD_MUTED = "#f4f1ec"
TEXT = "#111111"
MUTED = "#6f6a63"
BORDER = "#e8e1d8"
ACCENT = "#7c3aed"
BLACK = "#101010"
DANGER = "#b91c1c"


@dataclass(frozen=True)
class DictionaryEntry:
    kind: str
    label: str
    value: str
    source: str | None = None
    target: str | None = None


@dataclass(frozen=True)
class HistoryStats:
    total_words: int
    average_wpm: int
    active_days: int
    today_count: int
    total_entries: int


def _word_count(text: str) -> int:
    return len([part for part in str(text or "").split() if part.strip()])


def _parse_created_at(value: str | None) -> datetime | None:
    if not value:
        return None
    raw = str(value).strip()
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(raw)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone()


def _format_time(value: str | None) -> str:
    dt = _parse_created_at(value)
    if not dt:
        return "--:--"
    return dt.strftime("%H:%M")


def _format_day(value: str | None) -> str:
    dt = _parse_created_at(value)
    if not dt:
        return "SEM DATA"
    today = datetime.now().astimezone().date()
    if dt.date() == today:
        return "HOJE"
    return dt.strftime("%d/%m/%Y")


def build_history_stats(rows: list[dict[str, Any]]) -> HistoryStats:
    total_words = 0
    weighted_minutes = 0.0
    day_keys: set[str] = set()
    today = datetime.now().astimezone().date()
    today_count = 0

    for row in rows:
        text = str(row.get("text") or "")
        words = _word_count(text)
        total_words += words
        duration = row.get("duration_seconds")
        if isinstance(duration, (int, float)) and duration > 0 and words > 0:
            weighted_minutes += float(duration) / 60.0
        dt = _parse_created_at(row.get("created_at"))
        if dt:
            day_keys.add(dt.date().isoformat())
            if dt.date() == today:
                today_count += 1

    average_wpm = int(round(total_words / weighted_minutes)) if weighted_minutes > 0 else 0
    return HistoryStats(
        total_words=total_words,
        average_wpm=average_wpm,
        active_days=len(day_keys),
        today_count=today_count,
        total_entries=len(rows),
    )


def format_compact_number(value: int) -> str:
    value = int(value or 0)
    if value >= 1_000_000:
        return f"{value / 1_000_000:.1f}M".replace(".0M", "M")
    if value >= 1_000:
        return f"{value / 1_000:.1f}K".replace(".0K", "K")
    return str(value)


def format_dictionary_entries(data: dict[str, Any] | None) -> list[DictionaryEntry]:
    data = data or {}
    entries: list[DictionaryEntry] = []
    for term in data.get("vocabulary") or []:
        clean = " ".join(str(term or "").split())
        if clean:
            entries.append(DictionaryEntry(kind="vocabulary", label=f"{clean} ✨", value=clean))
    for item in data.get("replacements") or []:
        if not isinstance(item, dict):
            continue
        source = " ".join(str(item.get("from") or "").split())
        target = " ".join(str(item.get("to") or "").split())
        if source and target:
            entries.append(DictionaryEntry(kind="replacement", label=f"{source} → {target}", value=source, source=source, target=target))
    return entries


def _open_path(path: str | Path) -> None:
    target = str(path)
    if os.name == "nt":
        os.startfile(target)  # type: ignore[attr-defined]
        return
    import subprocess

    subprocess.Popen(["xdg-open", target])


def _make_button(parent, text: str, command: Callable[[], None], *, primary: bool = False, danger: bool = False):
    import tkinter as tk

    bg = BLACK if primary else ("#fff1f2" if danger else CARD_BG)
    fg = "#ffffff" if primary else (DANGER if danger else TEXT)
    btn = tk.Button(
        parent,
        text=text,
        command=command,
        bg=bg,
        fg=fg,
        activebackground=bg,
        activeforeground=fg,
        relief="flat",
        bd=0,
        padx=14,
        pady=8,
        font=("Segoe UI", 10, "bold"),
        cursor="hand2",
    )
    return btn


def _make_scroll_frame(parent, bg: str):
    import tkinter as tk

    outer = tk.Frame(parent, bg=bg)
    canvas = tk.Canvas(outer, bg=bg, highlightthickness=0, bd=0)
    scrollbar = tk.Scrollbar(outer, orient="vertical", command=canvas.yview)
    inner = tk.Frame(canvas, bg=bg)
    window_id = canvas.create_window((0, 0), window=inner, anchor="nw")

    def on_configure(_event=None):
        canvas.configure(scrollregion=canvas.bbox("all"))

    def on_canvas_configure(event):
        canvas.itemconfigure(window_id, width=event.width)

    def on_mousewheel(event):
        delta = int(-1 * (event.delta / 120)) if getattr(event, "delta", 0) else 0
        canvas.yview_scroll(delta, "units")

    inner.bind("<Configure>", on_configure)
    canvas.bind("<Configure>", on_canvas_configure)
    canvas.bind_all("<MouseWheel>", on_mousewheel)
    canvas.configure(yscrollcommand=scrollbar.set)
    canvas.pack(side="left", fill="both", expand=True)
    scrollbar.pack(side="right", fill="y")
    return outer, inner, canvas


def open_main_window(parent, config: dict, *, initial_tab: str = "home"):
    import tkinter as tk
    from tkinter import filedialog, messagebox, simpledialog

    import pyperclip

    history_store = HistoryStore(Path(config.get("history_db")))
    correction_store = CorrectionStore(Path(config.get("corrections_file")))

    root = tk.Toplevel(parent) if parent is not None else tk.Tk()
    root.title("Wispr PT-BR")
    root.geometry("1180x720")
    root.minsize(960, 580)
    root.configure(bg=APP_BG)

    try:
        root.iconbitmap(config.get("tray_icon"))
    except Exception:
        pass

    state = {"tab": initial_tab, "query": "", "selected_history": None}

    shell = tk.Frame(root, bg=APP_BG)
    shell.pack(fill="both", expand=True)

    sidebar = tk.Frame(shell, bg=SIDEBAR_BG, width=220)
    sidebar.pack(side="left", fill="y")
    sidebar.pack_propagate(False)

    content = tk.Frame(shell, bg=APP_BG)
    content.pack(side="left", fill="both", expand=True)

    logo = tk.Frame(sidebar, bg=SIDEBAR_BG)
    logo.pack(fill="x", padx=18, pady=(22, 18))
    tk.Label(logo, text="▮▮▮", bg=SIDEBAR_BG, fg="#3f3a46", font=("Segoe UI", 13, "bold")).pack(side="left")
    tk.Label(logo, text=" Wispr", bg=SIDEBAR_BG, fg=TEXT, font=("Segoe UI", 15, "bold")).pack(side="left")
    tk.Label(logo, text=" PT-BR", bg=SIDEBAR_BG, fg=TEXT, font=("Segoe UI", 9, "bold"), relief="solid", bd=1, padx=6, pady=2).pack(side="left", padx=(8, 0))

    nav_frame = tk.Frame(sidebar, bg=SIDEBAR_BG)
    nav_frame.pack(fill="x", padx=12)
    nav_buttons: dict[str, tk.Button] = {}

    def clear_content() -> None:
        for child in content.winfo_children():
            child.destroy()

    def set_tab(tab: str) -> None:
        state["tab"] = tab
        render()

    def nav_button(tab: str, text: str):
        btn = tk.Button(
            nav_frame,
            text=text,
            anchor="w",
            relief="flat",
            bd=0,
            padx=14,
            pady=10,
            bg=SIDEBAR_BG,
            fg=TEXT,
            activebackground="#ebe7df",
            activeforeground=TEXT,
            font=("Segoe UI", 10, "bold"),
            cursor="hand2",
            command=lambda: set_tab(tab),
        )
        btn.pack(fill="x", pady=2)
        nav_buttons[tab] = btn

    nav_button("home", "⌂  Home")
    nav_button("history", "▤  Histórico")
    nav_button("dictionary", "▣  Dicionário")
    nav_button("settings", "⚙  Configurações")

    spacer = tk.Frame(sidebar, bg=SIDEBAR_BG)
    spacer.pack(fill="both", expand=True)

    hotkey_card = tk.Frame(sidebar, bg="#f7ecff", highlightbackground="#ead7ff", highlightthickness=1)
    hotkey_card.pack(fill="x", padx=14, pady=(8, 10))
    tk.Label(hotkey_card, text="Ctrl+Win", bg="#f7ecff", fg="#5b21b6", font=("Segoe UI", 12, "bold")).pack(anchor="w", padx=14, pady=(12, 4))
    tk.Label(hotkey_card, text="Segure para falar.\nSolte para colar na janela ativa.", bg="#f7ecff", fg="#4c1d95", justify="left", font=("Segoe UI", 9)).pack(anchor="w", padx=14, pady=(0, 12))

    footer = tk.Frame(sidebar, bg=SIDEBAR_BG)
    footer.pack(fill="x", padx=12, pady=(0, 16))
    tk.Label(footer, text=f"Modelo: {config.get('model', 'base')}", bg=SIDEBAR_BG, fg=MUTED, font=("Segoe UI", 9)).pack(anchor="w", padx=10, pady=2)
    tk.Label(footer, text=f"Backend: {config.get('backend', 'faster-whisper')}", bg=SIDEBAR_BG, fg=MUTED, font=("Segoe UI", 9)).pack(anchor="w", padx=10, pady=2)

    def update_nav() -> None:
        for tab, btn in nav_buttons.items():
            selected = tab == state["tab"]
            btn.configure(bg="#e9e4dc" if selected else SIDEBAR_BG, fg=TEXT)

    def load_history_rows(limit: int = 5000) -> list[dict[str, Any]]:
        query = state.get("query", "").strip()
        return history_store.search(query, limit=limit) if query else history_store.list(limit=limit)

    def render_header(parent_frame, title: str, subtitle: str | None = None, action=None, action_text: str | None = None):
        header = tk.Frame(parent_frame, bg=CARD_BG)
        header.pack(fill="x", padx=36, pady=(28, 14))
        text_box = tk.Frame(header, bg=CARD_BG)
        text_box.pack(side="left", fill="x", expand=True)
        tk.Label(text_box, text=title, bg=CARD_BG, fg=TEXT, font=("Segoe UI", 17, "bold")).pack(anchor="w")
        if subtitle:
            tk.Label(text_box, text=subtitle, bg=CARD_BG, fg=MUTED, font=("Segoe UI", 10)).pack(anchor="w", pady=(4, 0))
        if action and action_text:
            _make_button(header, action_text, action, primary=True).pack(side="right")

    def make_page() -> tk.Frame:
        page_outer = tk.Frame(content, bg=APP_BG)
        page_outer.pack(fill="both", expand=True, padx=18, pady=18)
        page = tk.Frame(page_outer, bg=CARD_BG, highlightbackground=BORDER, highlightthickness=1)
        page.pack(fill="both", expand=True)
        return page

    def render_stats_card(parent_frame, rows: list[dict[str, Any]]) -> None:
        stats = build_history_stats(rows)
        card = tk.Frame(parent_frame, bg=CARD_MUTED, highlightbackground=BORDER, highlightthickness=1, width=250)
        card.pack(fill="x", pady=(0, 14))
        card.pack_propagate(False)
        body = tk.Frame(card, bg=CARD_MUTED)
        body.pack(fill="x", padx=24, pady=22)
        metrics = [
            (format_compact_number(stats.total_words), "palavras"),
            (str(stats.average_wpm or "—"), "wpm médio"),
            (str(stats.active_days), "dia(s) de uso"),
        ]
        for value, label in metrics:
            row = tk.Frame(body, bg=CARD_MUTED)
            row.pack(fill="x", pady=4)
            tk.Label(row, text=value, bg=CARD_MUTED, fg=TEXT, font=("Georgia", 21)).pack(side="left")
            tk.Label(row, text=f" {label}", bg=CARD_MUTED, fg=TEXT, font=("Segoe UI", 10)).pack(side="left", pady=(8, 0))
        sep = tk.Frame(card, bg=BORDER, height=1)
        sep.pack(fill="x", pady=(8, 0))
        profile = tk.Frame(card, bg=CARD_MUTED)
        profile.pack(fill="x", padx=24, pady=20)
        vocab_count = len(correction_store.data.get("vocabulary") or [])
        repl_count = len(correction_store.data.get("replacements") or [])
        tk.Label(profile, text="Seu perfil de voz", bg=CARD_MUTED, fg=TEXT, font=("Segoe UI", 11, "bold")).pack(anchor="w")
        tk.Label(profile, text=f"{vocab_count} termos e {repl_count} correções alimentando o Whisper.", bg=CARD_MUTED, fg=MUTED, wraplength=190, justify="left", font=("Segoe UI", 9)).pack(anchor="w", pady=(4, 10))
        bar_bg = tk.Frame(profile, bg="#ded9d1", height=6)
        bar_bg.pack(fill="x")
        bar_fill = tk.Frame(bar_bg, bg=ACCENT, height=6, width=min(190, 20 + (vocab_count + repl_count) * 8))
        bar_fill.pack(side="left")

    def history_row(parent_frame, row: dict[str, Any], *, selectable: bool = False):
        item = tk.Frame(parent_frame, bg=CARD_BG, highlightbackground=BORDER, highlightthickness=1)
        item.pack(fill="x", pady=0)
        time_label = tk.Label(item, text=_format_time(row.get("created_at")), bg=CARD_BG, fg=MUTED, width=9, anchor="n", font=("Segoe UI", 10))
        time_label.pack(side="left", padx=(14, 18), pady=16)
        text_label = tk.Label(item, text=row.get("text") or "", bg=CARD_BG, fg=TEXT, justify="left", anchor="w", wraplength=610, font=("Segoe UI", 10))
        text_label.pack(side="left", fill="x", expand=True, padx=(0, 12), pady=14)
        if selectable:
            def select(_event=None):
                state["selected_history"] = row
                for sibling in parent_frame.winfo_children():
                    try:
                        sibling.configure(bg=CARD_BG, highlightbackground=BORDER)
                        for grand in sibling.winfo_children():
                            grand.configure(bg=CARD_BG)
                    except Exception:
                        pass
                item.configure(bg="#f6f2ff", highlightbackground="#c4b5fd")
                time_label.configure(bg="#f6f2ff")
                text_label.configure(bg="#f6f2ff")
            item.bind("<Button-1>", select)
            time_label.bind("<Button-1>", select)
            text_label.bind("<Button-1>", select)
        return item

    def render_history_list(parent_frame, rows: list[dict[str, Any]], *, limit: int, selectable: bool = False) -> None:
        if not rows:
            empty = tk.Frame(parent_frame, bg=CARD_BG, highlightbackground=BORDER, highlightthickness=1)
            empty.pack(fill="x", pady=8)
            tk.Label(empty, text="Nenhuma transcrição ainda.", bg=CARD_BG, fg=MUTED, font=("Segoe UI", 11)).pack(anchor="w", padx=18, pady=18)
            return
        shown = rows[:limit]
        grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
        order: list[str] = []
        for row in shown:
            day = _format_day(row.get("created_at"))
            if day not in grouped:
                order.append(day)
            grouped[day].append(row)
        for day in order:
            tk.Label(parent_frame, text=day, bg=CARD_BG, fg=MUTED, font=("Segoe UI", 9, "bold")).pack(anchor="w", pady=(18, 8))
            group = tk.Frame(parent_frame, bg=CARD_BG)
            group.pack(fill="x")
            for row in grouped[day]:
                history_row(group, row, selectable=selectable)

    def render_home(page: tk.Frame) -> None:
        rows = history_store.list(limit=5000)
        render_header(page, "Bem-vindo de volta, Luis", "Seu histórico recente de ditado e perfil local do Whisper.")
        body = tk.Frame(page, bg=CARD_BG)
        body.pack(fill="both", expand=True, padx=36, pady=(0, 28))
        left = tk.Frame(body, bg=CARD_BG)
        left.pack(side="left", fill="both", expand=True, padx=(0, 24))
        right = tk.Frame(body, bg=CARD_BG, width=250)
        right.pack(side="right", fill="y")
        right.pack_propagate(False)
        render_history_list(left, rows, limit=8)
        render_stats_card(right, rows)
        _make_button(right, "Abrir dicionário", lambda: set_tab("dictionary"), primary=True).pack(fill="x", pady=(4, 8))
        _make_button(right, "Ver histórico completo", lambda: set_tab("history")).pack(fill="x")

    def render_history(page: tk.Frame) -> None:
        rows = load_history_rows(limit=5000)
        render_header(page, "Histórico", "Transcrições agrupadas por data, com busca, cópia e exportação.")
        toolbar = tk.Frame(page, bg=CARD_BG)
        toolbar.pack(fill="x", padx=36, pady=(0, 12))
        query_var = tk.StringVar(value=state.get("query", ""))
        search_entry = tk.Entry(toolbar, textvariable=query_var, bg="#fbfaf8", fg=TEXT, relief="solid", bd=1, font=("Segoe UI", 10))
        search_entry.pack(side="left", fill="x", expand=True, ipady=8)
        def do_search():
            state["query"] = query_var.get().strip()
            state["selected_history"] = None
            render()
        def copy_selected():
            selected = state.get("selected_history")
            if not selected:
                messagebox.showinfo("Wispr PT-BR", "Selecione uma transcrição primeiro.", parent=root)
                return
            pyperclip.copy(selected.get("text") or "")
            messagebox.showinfo("Wispr PT-BR", "Texto copiado para o clipboard.", parent=root)
        def create_fix_from_selected():
            selected = state.get("selected_history")
            if not selected:
                messagebox.showinfo("Wispr PT-BR", "Selecione uma transcrição do histórico primeiro.", parent=root)
                return
            original_text = str(selected.get("text") or "").strip()
            if not original_text:
                messagebox.showinfo("Wispr PT-BR", "A transcrição selecionada está vazia.", parent=root)
                return
            dialog = tk.Toplevel(root)
            dialog.title("Criar fix do histórico")
            dialog.geometry("720x520")
            dialog.configure(bg=CARD_BG)
            dialog.transient(root)
            dialog.grab_set()
            tk.Label(dialog, text="Criar fix", bg=CARD_BG, fg=TEXT, font=("Segoe UI", 16, "bold")).pack(anchor="w", padx=28, pady=(24, 4))
            tk.Label(
                dialog,
                text="Selecione uma transcrição, corrija uma palavra/trecho ou digite direto errado > certo. O fix entra no dicionário e passa a valer nas próximas transcrições.",
                bg=CARD_BG,
                fg=MUTED,
                wraplength=650,
                justify="left",
                font=("Segoe UI", 9),
            ).pack(anchor="w", padx=28, pady=(0, 14))
            tk.Label(dialog, text="Transcrição original", bg=CARD_BG, fg=MUTED, font=("Segoe UI", 9, "bold")).pack(anchor="w", padx=28)
            original_box = tk.Text(dialog, height=4, bg="#f4f1ec", fg=TEXT, relief="solid", bd=1, wrap="word", font=("Segoe UI", 10))
            original_box.pack(fill="x", padx=28, pady=(4, 12))
            original_box.insert("1.0", original_text)
            original_box.configure(state="disabled")
            tk.Label(dialog, text="Frase corrigida (edite só uma palavra/trecho)", bg=CARD_BG, fg=MUTED, font=("Segoe UI", 9, "bold")).pack(anchor="w", padx=28)
            corrected_box = tk.Text(dialog, height=4, bg="#fbfaf8", fg=TEXT, relief="solid", bd=1, wrap="word", font=("Segoe UI", 10))
            corrected_box.pack(fill="x", padx=28, pady=(4, 12))
            corrected_box.insert("1.0", original_text)
            quick_var = tk.StringVar()
            tk.Label(dialog, text='Ou fix rápido: errado > certo  |  exemplo: "lasarentinha" > "lazarentinha"', bg=CARD_BG, fg=MUTED, font=("Segoe UI", 9, "bold")).pack(anchor="w", padx=28)
            quick_entry = tk.Entry(dialog, textvariable=quick_var, bg="#fbfaf8", fg=TEXT, relief="solid", bd=1, font=("Segoe UI", 11))
            quick_entry.pack(fill="x", padx=28, ipady=8, pady=(4, 0))
            actions = tk.Frame(dialog, bg=CARD_BG)
            actions.pack(fill="x", padx=28, pady=(24, 0))
            def save_fix():
                expression = quick_var.get().strip()
                corrected_text = " ".join(corrected_box.get("1.0", "end").split())
                try:
                    if expression:
                        source, target = parse_replacement_expression(expression)
                        correction_store.add_replacement(source, target)
                        corrected_text = correction_store.apply(original_text)
                    else:
                        source, target = infer_replacement_from_text_edit(original_text, corrected_text)
                        correction_store.add_replacement(source, target)
                    if selected.get("id") and corrected_text and corrected_text != original_text:
                        history_store.update_text(int(selected["id"]), corrected_text)
                    correction_store.data = correction_store._load()
                except ValueError as exc:
                    messagebox.showinfo("Wispr PT-BR", str(exc), parent=dialog)
                    return
                except Exception as exc:
                    messagebox.showerror("Wispr PT-BR", f"Não consegui salvar o fix:\n{exc}", parent=dialog)
                    return
                dialog.destroy()
                state["selected_history"] = None
                render()
                messagebox.showinfo("Wispr PT-BR", f"Fix salvo no dicionário:\n{source} → {target}", parent=root)
            _make_button(actions, "Cancelar", dialog.destroy).pack(side="right", padx=(8, 0))
            _make_button(actions, "Salvar fix", save_fix, primary=True).pack(side="right")
            dialog.bind("<Return>", lambda _event: save_fix())
            corrected_box.focus_set()
        def export_csv():
            path = filedialog.asksaveasfilename(
                parent=root,
                title="Exportar histórico CSV",
                defaultextension=".csv",
                filetypes=[("CSV", "*.csv")],
                initialfile="wispr-history.csv",
            )
            if not path:
                return
            history_store.export_csv(path, query=state.get("query") or None)
            messagebox.showinfo("Wispr PT-BR", f"Histórico exportado para:\n{path}", parent=root)
        _make_button(toolbar, "Buscar", do_search, primary=True).pack(side="left", padx=(8, 0))
        _make_button(toolbar, "Copiar", copy_selected).pack(side="left", padx=(8, 0))
        _make_button(toolbar, "Criar fix", create_fix_from_selected, primary=True).pack(side="left", padx=(8, 0))
        _make_button(toolbar, "Exportar CSV", export_csv).pack(side="left", padx=(8, 0))
        search_entry.bind("<Return>", lambda _event: do_search())
        scroll, inner, _canvas = _make_scroll_frame(page, CARD_BG)
        scroll.pack(fill="both", expand=True, padx=36, pady=(0, 28))
        render_history_list(inner, rows, limit=500, selectable=True)
        search_entry.focus_set()

    def add_dictionary_dialog() -> None:
        dialog = tk.Toplevel(root)
        dialog.title("Adicionar ao Dicionário")
        dialog.geometry("520x310")
        dialog.configure(bg=CARD_BG)
        dialog.transient(root)
        dialog.grab_set()
        tk.Label(dialog, text="Adicionar", bg=CARD_BG, fg=TEXT, font=("Segoe UI", 16, "bold")).pack(anchor="w", padx=28, pady=(24, 8))
        kind_var = tk.StringVar(value="vocabulary")
        row_kind = tk.Frame(dialog, bg=CARD_BG)
        row_kind.pack(fill="x", padx=28, pady=(0, 14))
        tk.Radiobutton(row_kind, text="Termo / vocabulário ✨", variable=kind_var, value="vocabulary", bg=CARD_BG, fg=TEXT, activebackground=CARD_BG, font=("Segoe UI", 10)).pack(side="left")
        tk.Radiobutton(row_kind, text="Correção →", variable=kind_var, value="replacement", bg=CARD_BG, fg=TEXT, activebackground=CARD_BG, font=("Segoe UI", 10)).pack(side="left", padx=(18, 0))
        term_var = tk.StringVar()
        from_var = tk.StringVar()
        to_var = tk.StringVar()
        fields = tk.Frame(dialog, bg=CARD_BG)
        fields.pack(fill="x", padx=28)
        def draw_fields(*_args):
            for child in fields.winfo_children():
                child.destroy()
            if kind_var.get() == "vocabulary":
                tk.Label(fields, text="Grafia exata", bg=CARD_BG, fg=MUTED, font=("Segoe UI", 9, "bold")).pack(anchor="w")
                entry = tk.Entry(fields, textvariable=term_var, bg="#fbfaf8", relief="solid", bd=1, font=("Segoe UI", 11))
                entry.pack(fill="x", ipady=8, pady=(4, 8))
                tk.Label(fields, text="Exemplo: Supabase, DevTools, LTCAT, nome da sua empresa.", bg=CARD_BG, fg=MUTED, font=("Segoe UI", 9)).pack(anchor="w")
                entry.focus_set()
            else:
                grid = tk.Frame(fields, bg=CARD_BG)
                grid.pack(fill="x")
                tk.Label(grid, text="Quando entender", bg=CARD_BG, fg=MUTED, font=("Segoe UI", 9, "bold")).grid(row=0, column=0, sticky="w")
                tk.Label(grid, text="Corrigir para", bg=CARD_BG, fg=MUTED, font=("Segoe UI", 9, "bold")).grid(row=0, column=1, sticky="w", padx=(10, 0))
                e1 = tk.Entry(grid, textvariable=from_var, bg="#fbfaf8", relief="solid", bd=1, font=("Segoe UI", 11))
                e2 = tk.Entry(grid, textvariable=to_var, bg="#fbfaf8", relief="solid", bd=1, font=("Segoe UI", 11))
                e1.grid(row=1, column=0, sticky="we", ipady=8, pady=(4, 8))
                e2.grid(row=1, column=1, sticky="we", ipady=8, pady=(4, 8), padx=(10, 0))
                grid.grid_columnconfigure(0, weight=1)
                grid.grid_columnconfigure(1, weight=1)
                tk.Label(fields, text='Exemplo: "Indos" → "Windows".', bg=CARD_BG, fg=MUTED, font=("Segoe UI", 9)).pack(anchor="w")
                e1.focus_set()
        kind_var.trace_add("write", draw_fields)
        draw_fields()
        actions = tk.Frame(dialog, bg=CARD_BG)
        actions.pack(fill="x", padx=28, pady=(24, 0))
        def save():
            if kind_var.get() == "vocabulary":
                value = term_var.get().strip()
                if not value:
                    messagebox.showinfo("Wispr PT-BR", "Digite a grafia exata do termo.", parent=dialog)
                    return
                correction_store.add_vocabulary(value)
            else:
                source = from_var.get().strip()
                target = to_var.get().strip()
                if not source or not target:
                    messagebox.showinfo("Wispr PT-BR", "Preencha os dois campos da correção.", parent=dialog)
                    return
                correction_store.add_replacement(source, target)
            correction_store.data = correction_store._load()
            dialog.destroy()
            render()
        _make_button(actions, "Cancelar", dialog.destroy).pack(side="right", padx=(8, 0))
        _make_button(actions, "Salvar", save, primary=True).pack(side="right")
        dialog.bind("<Return>", lambda _event: save())

    def render_dictionary(page: tk.Frame) -> None:
        correction_store.data = correction_store._load()
        entries = format_dictionary_entries(correction_store.data)
        render_header(page, "Dicionário", "Termos preferidos e correções que deixam a transcrição mais natural.", add_dictionary_dialog, "Adicionar")
        body = tk.Frame(page, bg=CARD_BG)
        body.pack(fill="both", expand=True, padx=36, pady=(0, 28))
        if not entries:
            tk.Label(body, text="Nenhum termo cadastrado ainda.", bg=CARD_BG, fg=MUTED, font=("Segoe UI", 11)).pack(anchor="w", pady=18)
            return
        scroll, inner, _canvas = _make_scroll_frame(body, CARD_BG)
        scroll.pack(fill="both", expand=True)
        for entry in entries:
            row = tk.Frame(inner, bg=CARD_BG, highlightbackground=BORDER, highlightthickness=1)
            row.pack(fill="x")
            left = tk.Frame(row, bg=CARD_BG)
            left.pack(side="left", fill="x", expand=True, padx=16, pady=14)
            tk.Label(left, text=entry.label, bg=CARD_BG, fg=TEXT, font=("Segoe UI", 11)).pack(anchor="w")
            kind_text = "termo preferido" if entry.kind == "vocabulary" else "correção pós-transcrição"
            tk.Label(left, text=kind_text, bg=CARD_BG, fg=MUTED, font=("Segoe UI", 8)).pack(anchor="w", pady=(3, 0))
            def remove_entry(item=entry):
                if item.kind == "vocabulary":
                    correction_store.remove_vocabulary(item.value)
                else:
                    correction_store.remove_replacement(item.value)
                correction_store.data = correction_store._load()
                render()
            _make_button(row, "Remover", remove_entry, danger=True).pack(side="right", padx=12, pady=10)

    def render_settings(page: tk.Frame) -> None:
        render_header(page, "Configurações", "Resumo local do app. Ajustes avançados continuam no config.json.")
        body = tk.Frame(page, bg=CARD_BG)
        body.pack(fill="both", expand=True, padx=36, pady=(0, 28))
        rows = [
            ("Hotkey", "Ctrl+Win segurado"),
            ("Backend", str(config.get("backend", "faster-whisper"))),
            ("Modelo", str(config.get("model", "base"))),
            ("Compute", str(config.get("compute_type", "int8"))),
            ("Threads", str(config.get("cpu_threads", "auto"))),
            ("VAD", "ativo" if config.get("vad_filter", True) else "inativo"),
            ("Anti-repetição", f"penalty={config.get('repetition_penalty', 1.0)} / ngram={config.get('no_repeat_ngram_size', 0)}"),
            ("Idioma", str(config.get("language", "pt"))),
            ("Histórico", str(config.get("history_db"))),
            ("Dicionário", str(config.get("corrections_file"))),
            ("Config", str(config.get("_config_path") or "config.json")),
        ]
        for key, value in rows:
            row = tk.Frame(body, bg=CARD_BG, highlightbackground=BORDER, highlightthickness=1)
            row.pack(fill="x")
            tk.Label(row, text=key, bg=CARD_BG, fg=MUTED, width=16, anchor="w", font=("Segoe UI", 10, "bold")).pack(side="left", padx=16, pady=14)
            tk.Label(row, text=value, bg=CARD_BG, fg=TEXT, anchor="w", justify="left", wraplength=720, font=("Segoe UI", 10)).pack(side="left", fill="x", expand=True, padx=(0, 16), pady=14)
        actions = tk.Frame(body, bg=CARD_BG)
        actions.pack(fill="x", pady=(18, 0))
        _make_button(actions, "Abrir config.json", lambda: _open_path(config.get("_config_path") or "config.json"), primary=True).pack(side="left")
        _make_button(actions, "Abrir pasta do app", lambda: _open_path(Path(config.get("_config_path") or ".").parent)).pack(side="left", padx=10)
        _make_button(actions, "Abrir histórico CSV", lambda: set_tab("history")).pack(side="left")

    def render() -> None:
        update_nav()
        clear_content()
        page = make_page()
        if state["tab"] == "history":
            render_history(page)
        elif state["tab"] == "dictionary":
            render_dictionary(page)
        elif state["tab"] == "settings":
            render_settings(page)
        else:
            render_home(page)

    if initial_tab in {"corrections", "vocabulary"}:
        state["tab"] = "dictionary"
    elif initial_tab not in {"home", "history", "dictionary", "settings"}:
        state["tab"] = "home"

    render()
    root.lift()
    try:
        root.focus_force()
    except Exception:
        pass
    return root


def open_history_window(parent, config: dict):
    return open_main_window(parent, config, initial_tab="history")


def open_corrections_window(parent, config: dict):
    return open_main_window(parent, config, initial_tab="dictionary")


def open_dashboard_window(parent, config: dict):
    return open_main_window(parent, config, initial_tab="home")


def run_dashboard_gui(config: dict) -> int:
    root = open_dashboard_window(None, config)
    root.mainloop()
    return 0


def run_history_gui(config: dict) -> int:
    root = open_history_window(None, config)
    root.mainloop()
    return 0


def run_corrections_gui(config: dict) -> int:
    root = open_corrections_window(None, config)
    root.mainloop()
    return 0
