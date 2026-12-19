from __future__ import annotations

from datetime import datetime
from dataclasses import replace
import os
from pathlib import Path
import queue
import shutil
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from main import _language_state, _read_ui_language, _ui_text, _write_ui_language

from . import __version__
from .core import (AuditLog, POLICY, PROTECTED, REVIEW, SAFE, in_onedrive,
                   prepare_views, recycle_selected, scan, human_size, activity_log_path,
                   CAT_SAFE, CAT_REVIEW, CAT_ANALYSIS, CAT_PROTECTED, ALL_CATEGORIES_V2)
from .policies import PolicyStore, SystemContext, apply_decisions, policy_label, absolute


class CleanerApp:
    def __init__(self, window, log_path=None, policy_path=None):
        self.window = window
        self._language_path, self._language, self._language_messages, self._language_issue = _language_state()
        self._display_labels = {
            entry["ko"]: entry["en"] for key, entry in self._language_messages.items() if key.startswith("tk_enum_")
        } if self._language == "en" else {}
        window.title(self._tr('tk_001', 'JY File Cleaner v{p1} — 스마트 디스크 분석 & 안전 정리', p1=f'{__version__}'))
        window.geometry("1280x850")
        window.minsize(980, 640)

        # 현대적인 Windows 다크 유틸리티 테마 (bootstrap-dark) 적용 시도
        try:
            import ttkbootstrap as tb
            if hasattr(window, "style"):
                self.style = window.style
            elif isinstance(window, getattr(tb, "Window", type(None))):
                self.style = window.style
            else:
                self.style = tb.Style(theme="bootstrap-dark")
        except Exception:
            self.style = ttk.Style(window)

        self.messages = queue.Queue()
        self.cancel = threading.Event()
        self.busy = False
        self.result = None
        self.items = {}
        self.selected = set()
        self.page = 0
        self.folder_page = 0
        self.page_size = 300
        self.page_ids = []
        self.summary_targets = {}
        self.summary_keys = []
        self.log = None
        self.log_path = log_path or activity_log_path()
        self.policy_path = policy_path or (Path(log_path).parent / "policies.json" if log_path else self.log_path.parent.parent / "policies.json")
        self.context = SystemContext()
        self.view_mode = tk.StringVar(value="그룹 요약")
        self.detail_ids = None
        self.folder = tk.StringVar()
        self.filter = tk.StringVar(value="전체")
        self.drive = tk.StringVar()
        self.analysis_mode = tk.StringVar(value="폴더 용량")
        self.page_label = tk.StringVar()
        self.status = tk.StringVar(value=self._tr('tk_005', '검사할 드라이브 또는 폴더를 선택하고 [검색]을 누르세요. 자동 전체 검색은 하지 않습니다.'))
        self.summary = tk.StringVar(value=self._tr('tk_006', '선택 0개 · 예상 정리 용량 0 B'))
        self.search_query = tk.StringVar()

        # 실시간 검사 진행 상태 관리 변수 (최우선 UX 시스템)
        self.scan_start_time = 0.0
        self.scan_timer_id = None
        self.scan_status_badge = tk.StringVar(value=self._tr('tk_007', '● 대기 중'))
        self.scan_phase_str = tk.StringVar(value=self._tr('tk_008', '검사 대기'))
        self.scan_files_str = tk.StringVar(value=self._tr('tk_009', '0개'))
        self.scan_folders_str = tk.StringVar(value=self._tr('tk_010', '0개'))
        self.scan_cands_str = tk.StringVar(value=self._tr('tk_011', '0개'))
        self.scan_bytes_str = tk.StringVar(value="0.0 B")
        self.scan_elapsed_str = tk.StringVar(value="00:00")
        self.scan_current_path = tk.StringVar(value=self._tr('tk_012', '검사할 폴더를 선택하고 [검사 시작]을 누르세요.'))
        self.scan_percent_str = tk.StringVar(value="")

        # 상세 패널용 관찰 변수
        self.detail_role = tk.StringVar(value=self._tr('tk_013', '목록에서 파일을 선택하면 역할과 정체가 여기에 표시됩니다.'))
        self.detail_app = tk.StringVar(value="—")
        self.detail_reason = tk.StringVar(value="—")
        self.detail_impact = tk.StringVar(value="—")
        self.detail_rec = tk.StringVar(value="—")
        self.detail_saving = tk.StringVar(value="—")

        # 대시보드 카드 통계 텍스트 변수
        self.card_safe_txt = tk.StringVar(value=self._tr('tk_014', '0개 · 0.0 B'))
        self.card_review_txt = tk.StringVar(value=self._tr('tk_015', '0개 · 0.0 B 절감'))
        self.card_analysis_txt = tk.StringVar(value=self._tr('tk_016', '0개 · 0.0 B'))
        self.card_protected_txt = tk.StringVar(value=self._tr('tk_017', '0개 · 0.0 B'))

        self._build()
        window.protocol("WM_DELETE_WINDOW", self.close)
        window.after(100, self.poll)

    def _tr(self, key, fallback, **values):
        return _ui_text(self._language_messages, self._language, key, fallback, **values)

    def _label(self, value):
        return self._display_labels.get(value, value)

    def _choice(self, parent, variable, values, width, on_select=None):
        if self._language == "ko":
            combo = ttk.Combobox(parent, textvariable=variable, values=values, state="readonly", width=width)
            if on_select:
                combo.bind("<<ComboboxSelected>>", on_select)
            return combo

        labels = tuple(self._label(value) for value in values)
        if len(set(labels)) != len(values):
            labels = tuple(values)
        displayed = tk.StringVar(parent, value=self._label(variable.get()))
        combo = ttk.Combobox(parent, textvariable=displayed, values=labels, state="readonly", width=width)

        def refresh(*_):
            value = variable.get()
            displayed.set(labels[values.index(value)] if value in values else value)

        def select(event):
            index = combo.current()
            if index >= 0:
                variable.set(values[index])
                if on_select:
                    on_select(event)

        trace = variable.trace_add("write", refresh)
        combo.bind("<<ComboboxSelected>>", select)
        combo.bind("<Destroy>", lambda _: variable.trace_remove("write", trace), add="+")
        refresh()
        return combo

    def _language_controls(self, parent):
        choice = tk.StringVar(parent, value="English" if self._language == "en" else "한국어")
        ttk.Label(parent, text=self._tr("language_label", "표시 언어")).pack(side="left", padx=(6, 3))
        ttk.Combobox(parent, textvariable=choice, values=("한국어", "English"),
                     width=9, state="disabled" if self._language_issue else "readonly").pack(side="left")

        def save():
            language = "en" if choice.get() == "English" else "ko"
            try:
                _read_ui_language(self._language_path)
                _write_ui_language(self._language_path, language)
            except (OSError, ValueError):
                message = self._tr("language_write_failed", "언어를 저장할 수 없습니다. 기존 설정을 유지합니다.")
            else:
                message = self._tr("language_saved", "언어를 저장했습니다. 앱을 다시 시작하면 적용됩니다.")
            messagebox.showinfo(self._tr("language_label", "표시 언어"), message, parent=self.window)

        ttk.Button(parent, text=self._tr("language_save", "언어 저장"), command=save,
                   state="disabled" if self._language_issue else "normal").pack(side="left", padx=3)
        if self._language_issue:
            ttk.Label(parent, text="한국어로 실행 중").pack(side="left", padx=3)

    def _build(self):
        outer = ttk.Frame(self.window, padding=(16, 12, 16, 12))
        outer.pack(fill="both", expand=True)

        # -------------------------------------------------------------
        # 1. 상단 타이틀 & 상태 헤더 (Header Card)
        # -------------------------------------------------------------
        header = ttk.Frame(outer)
        header.pack(fill="x", pady=(0, 10))

        title_box = ttk.Frame(header)
        title_box.pack(side="left")
        ttk.Label(title_box, text=f"🛡️ JY File Cleaner v{__version__}", font=("맑은 고딕", 16, "bold")).pack(side="left")
        ttk.Label(title_box, text=self._tr('tk_018', '  안전한 파일 분석 · 스마트 디스크 정리'), font=("맑은 고딕", 9), foreground="#0dcaf0").pack(side="left", padx=10, pady=(4, 0))

        badge_box = ttk.Frame(header)
        badge_box.pack(side="right")
        self.badge_lbl = ttk.Label(badge_box, textvariable=self.scan_status_badge, font=("맑은 고딕", 10, "bold"), foreground="#20c997")
        self.badge_lbl.pack(side="left", padx=(0, 12))
        self.policy_button = ttk.Button(badge_box, text=self._tr('tk_019', '⚙️ 그룹·선택 정책 승인…'), command=self.policy_dialog)
        self._language_controls(badge_box)
        self.policy_button.pack(side="right")

        # -------------------------------------------------------------
        # 2. 검사 컨트롤 카드 (Top Control Card)
        # -------------------------------------------------------------
        ctrl_card = ttk.LabelFrame(outer, text=self._tr('tk_020', ' 📁 검사 위치 및 실행 '), padding=(12, 8, 12, 10))
        ctrl_card.pack(fill="x", pady=(0, 10))

        self.drives = ttk.Combobox(ctrl_card, textvariable=self.drive, values=os.listdrives(), state="readonly", width=8)
        self.drives.pack(side="left", padx=(0, 6))
        self.drives.bind("<<ComboboxSelected>>", lambda _: self.set_root(self.drive.get()))

        entry_path = ttk.Entry(ctrl_card, textvariable=self.folder, state="readonly")
        entry_path.pack(side="left", fill="x", expand=True, padx=(0, 8))

        self.pick = ttk.Button(ctrl_card, text=self._tr('tk_021', '폴더 선택…'), command=self.choose)
        self.pick.pack(side="left", padx=(0, 6))

        self.search = ttk.Button(ctrl_card, text=self._tr('tk_022', '🔍 검사 시작'), command=self.start_scan, width=12)
        self.search.pack(side="left", padx=(0, 6))

        self.stop = ttk.Button(ctrl_card, text=self._tr('tk_023', '검사 취소'), command=self.cancel_scan, state="disabled", width=10)
        self.stop.pack(side="left")

        # -------------------------------------------------------------
        # 3. 실시간 검사 진행 패널 (Live Progress Dashboard) — 최우선 구현
        # -------------------------------------------------------------
        self.progress_panel = ttk.LabelFrame(outer, text=self._tr('tk_024', ' ⚡ 실시간 검사 진행 상태 '), padding=(14, 10, 14, 10))
        self.progress_panel.pack(fill="x", pady=(0, 10))

        # 3-1. 진행 단계 & 경과 시간
        prog_top = ttk.Frame(self.progress_panel)
        prog_top.pack(fill="x", pady=(0, 6))

        step_box = ttk.Frame(prog_top)
        step_box.pack(side="left")
        ttk.Label(step_box, text=self._tr('tk_025', '현재 단계:'), font=("맑은 고딕", 9, "bold")).pack(side="left", padx=(0, 4))
        self.phase_lbl = ttk.Label(step_box, textvariable=self.scan_phase_str, font=("맑은 고딕", 9, "bold"), foreground="#0dcaf0")
        self.phase_lbl.pack(side="left")

        time_box = ttk.Frame(prog_top)
        time_box.pack(side="right")
        ttk.Label(time_box, text=self._tr('tk_026', '⏱️ 경과 시간:'), font=("맑은 고딕", 9)).pack(side="left", padx=(0, 4))
        self.timer_lbl = ttk.Label(time_box, textvariable=self.scan_elapsed_str, font=("맑은 고딕", 10, "bold"), foreground="#ffc107")
        self.timer_lbl.pack(side="right")

        # 3-2. 실시간 카운트 4열 미니 메트릭
        metric_bar = ttk.Frame(self.progress_panel)
        metric_bar.pack(fill="x", pady=(0, 6))
        metric_bar.columnconfigure(0, weight=1)
        metric_bar.columnconfigure(1, weight=1)
        metric_bar.columnconfigure(2, weight=1)
        metric_bar.columnconfigure(3, weight=1)

        def make_metric(col, label, var, color):
            f = ttk.Frame(metric_bar, padding=(6, 3, 6, 3), relief="groove")
            f.grid(row=0, column=col, sticky="nsew", padx=3)
            ttk.Label(f, text=self._label(label), font=("맑은 고딕", 8), foreground="#94a3b8").pack(anchor="w")
            ttk.Label(f, textvariable=var, font=("맑은 고딕", 10, "bold"), foreground=color).pack(anchor="w")

        make_metric(0, "📄 검사한 파일", self.scan_files_str, "#f8f9fa")
        make_metric(1, "📁 탐색한 폴더", self.scan_folders_str, "#adb5bd")
        make_metric(2, "🎯 탐지된 후보", self.scan_cands_str, "#ffc107")
        make_metric(3, "📊 검사한 용량", self.scan_bytes_str, "#0dcaf0")

        # 3-3. 현재 검사 경로 표시
        prog_path_row = ttk.Frame(self.progress_panel)
        prog_path_row.pack(fill="x", pady=(0, 6))
        ttk.Label(prog_path_row, text=self._tr('tk_027', '현재 위치:'), font=("맑은 고딕", 8, "bold"), foreground="#94a3b8").pack(side="left", padx=(0, 6))
        self.path_lbl = ttk.Label(prog_path_row, textvariable=self.scan_current_path, font=("맑은 고딕", 8), foreground="#e2e8f0")
        self.path_lbl.pack(side="left", fill="x", expand=True)

        # 3-4. 움직이는 Progress Bar
        self.progress = ttk.Progressbar(self.progress_panel, mode="indeterminate")
        self.progress.pack(fill="x")

        # -------------------------------------------------------------
        # 4. 요약 대시보드 카드 4종 (Summary Cards)
        # -------------------------------------------------------------
        dashboard = ttk.Frame(outer)
        dashboard.pack(fill="x", pady=(0, 10))
        dashboard.columnconfigure(0, weight=1)
        dashboard.columnconfigure(1, weight=1)
        dashboard.columnconfigure(2, weight=1)
        dashboard.columnconfigure(3, weight=1)

        def make_card(col, title, txt_var, sub_txt, color, filter_val):
            card = ttk.Frame(dashboard, padding=8, relief="solid")
            card.grid(row=0, column=col, sticky="nsew", padx=3)
            lbl_title = ttk.Label(card, text=self._label(title), font=("맑은 고딕", 9, "bold"), foreground=color)
            lbl_title.pack(anchor="w")
            lbl_stat = ttk.Label(card, textvariable=txt_var, font=("맑은 고딕", 12, "bold"))
            lbl_stat.pack(anchor="w", pady=(2, 2))
            lbl_sub = ttk.Label(card, text=self._label(sub_txt), font=("맑은 고딕", 8), foreground="#94a3b8")
            lbl_sub.pack(anchor="w")
            btn = ttk.Button(card, text=self._tr('tk_028', '모아보기'), width=8, command=lambda: self.filter_by_card(filter_val))
            btn.pack(anchor="e", pady=(3, 0))

        make_card(0, "① 안전 정리 가능", self.card_safe_txt, "검증된 캐시 · 즉시 안전 정리", "#20c997", CAT_SAFE)
        make_card(1, "② 사용자 검토 필요", self.card_review_txt, "중복 사본 · 다운로드 설치파일", "#fd7e14", CAT_REVIEW)
        make_card(2, "③ 추가 분석 필요", self.card_analysis_txt, "대용량 파일 · 미확정 아카이브", "#0dcaf0", CAT_ANALYSIS)
        make_card(3, "④ 보호 파일", self.card_protected_txt, "소스코드 · DB · 시스템 보호", "#adb5bd", CAT_PROTECTED)

        # -------------------------------------------------------------
        # 5. 검색창 및 필터 툴바
        # -------------------------------------------------------------
        toolbar = ttk.Frame(outer)
        toolbar.pack(fill="x", pady=(0, 8))
        self.mode_combo = self._choice(toolbar, self.view_mode, ("그룹 요약", "파일 상세"), 13, self.change_mode)
        self.mode_combo.pack(side="left", padx=(0, 6))

        self.combo = self._choice(toolbar, self.filter,
                                  ("전체", CAT_SAFE, CAT_REVIEW, CAT_ANALYSIS, CAT_PROTECTED,
                                          SAFE, POLICY, REVIEW, PROTECTED, "캐시", "임시파일",
                                          "백업 (검토)", "ZIP (검토)", "로그 (검토)", "중복 파일 (검토)", "오래된/대용량 (검토)"),
                                  23, self.change_filter)
        self.combo.pack(side="left", padx=(0, 6))

        ttk.Label(toolbar, text=self._tr('tk_029', '검색:')).pack(side="left", padx=(6, 2))
        self.search_entry = ttk.Entry(toolbar, textvariable=self.search_query, width=20)
        self.search_entry.pack(side="left", padx=(0, 6))
        self.search_entry.bind("<KeyRelease>", lambda _: self.on_search())

        self.select_all = ttk.Button(toolbar, text=self._tr('tk_030', '표시 항목 선택'), command=self.select_visible)
        self.select_all.pack(side="left", padx=4)
        self.clear = ttk.Button(toolbar, text=self._tr('tk_031', '전체 선택 해제'), command=self.clear_selection)
        self.clear.pack(side="left")

        # -------------------------------------------------------------
        # 6. 메인 탭 & 결과 목록 Treeview & 파일 상세 카드
        # -------------------------------------------------------------
        self.tabs = ttk.Notebook(outer)
        self.tabs.pack(fill="both", expand=True)

        table = ttk.Frame(self.tabs)
        self.tabs.add(table, text=self._tr('tk_032', '자동 정리 / 검토 필요'))

        # 테이블 상단: Treeview
        tree_frame = ttk.Frame(table)
        tree_frame.pack(fill="both", expand=True)

        cols = ("check", "safety", "category", "name", "path", "size", "modified", "reason")
        self.tree = ttk.Treeview(tree_frame, columns=cols, show="tree headings", selectmode="browse")
        self.tree.heading("#0", text=self._tr('tk_033', '검토 묶음 (종류·폴더)'))
        self.tree.column("#0", width=210, minwidth=100)
        widths = (45, 95, 110, 180, 290, 95, 140, 290)
        for col, title, width in zip(cols, ("선택", "안전 분류", "유형", "파일명/폴더", "전체 경로", "크기", "수정 날짜", "분류 이유"), widths):
            self.tree.heading(col, text=self._label(title))
            self.tree.column(col, width=width, minwidth=40, stretch=col in {"path", "reason"})

        self.tree.tag_configure("review", foreground="#fd7e14")
        self.tree.tag_configure("safe", foreground="#20c997")
        self.tree.tag_configure("policy", foreground="#3d8bfd")
        self.tree.tag_configure("protected", foreground="#adb5bd")
        self.tree.pack(side="left", fill="both", expand=True)

        tree_scroll_y = ttk.Scrollbar(tree_frame, orient="vertical", command=self.tree.yview)
        tree_scroll_y.pack(side="right", fill="y")
        tree_scroll_x = ttk.Scrollbar(table, orient="horizontal", command=self.tree.xview)
        tree_scroll_x.pack(fill="x")
        self.tree.configure(yscrollcommand=tree_scroll_y.set, xscrollcommand=tree_scroll_x.set)

        self.tree.bind("<Button-1>", self.click)
        self.tree.bind("<space>", self.space)
        self.tree.bind("<Double-1>", self.open_summary)
        self.tree.bind("<<TreeviewOpen>>", self.open_summary)
        self.tree.bind("<<TreeviewSelect>>", self.on_tree_select)

        # 테이블 하단: 파일 상세 분석 카드 패널 (File Detail Card)
        self.detail_frame = ttk.LabelFrame(table, text=self._tr('tk_034', ' 📌 선택 파일 정체 및 분석 상세 '), padding=(12, 8, 12, 8))
        self.detail_frame.pack(fill="x", pady=(6, 0))
        self.detail_frame.columnconfigure(1, weight=1)
        self.detail_frame.columnconfigure(3, weight=1)

        ttk.Label(self.detail_frame, text=self._tr('tk_035', '• 파일 정체 & 역할:'), font=("맑은 고딕", 9, "bold")).grid(row=0, column=0, sticky="w", padx=(0, 4))
        self.lbl_detail_role = ttk.Label(self.detail_frame, textvariable=self.detail_role, font=("맑은 고딕", 9), foreground="#0dcaf0", wraplength=480)
        self.lbl_detail_role.grid(row=0, column=1, sticky="w", padx=(0, 16))

        ttk.Label(self.detail_frame, text=self._tr('tk_036', '• 관련 프로그램:'), font=("맑은 고딕", 9, "bold")).grid(row=0, column=2, sticky="w", padx=(0, 4))
        self.lbl_detail_app = ttk.Label(self.detail_frame, textvariable=self.detail_app, font=("맑은 고딕", 9), foreground="#f8f9fa", wraplength=380)
        self.lbl_detail_app.grid(row=0, column=3, sticky="w")

        ttk.Label(self.detail_frame, text=self._tr('tk_037', '• 탐지 이유 & 근거:'), font=("맑은 고딕", 9, "bold")).grid(row=1, column=0, sticky="w", padx=(0, 4), pady=(4, 0))
        self.lbl_detail_reason = ttk.Label(self.detail_frame, textvariable=self.detail_reason, font=("맑은 고딕", 9), foreground="#cbd5e1", wraplength=480)
        self.lbl_detail_reason.grid(row=1, column=1, sticky="w", padx=(0, 16), pady=(4, 0))

        ttk.Label(self.detail_frame, text=self._tr('tk_038', '• 정리 시 영향:'), font=("맑은 고딕", 9, "bold")).grid(row=1, column=2, sticky="w", padx=(0, 4), pady=(4, 0))
        self.lbl_detail_impact = ttk.Label(self.detail_frame, textvariable=self.detail_impact, font=("맑은 고딕", 9), foreground="#fd7e14", wraplength=380)
        self.lbl_detail_impact.grid(row=1, column=3, sticky="w", pady=(4, 0))

        ttk.Label(self.detail_frame, text=self._tr('tk_039', '• 추천 처리 & 절감:'), font=("맑은 고딕", 9, "bold")).grid(row=2, column=0, sticky="w", padx=(0, 4), pady=(4, 0))
        self.lbl_detail_rec = ttk.Label(self.detail_frame, textvariable=self.detail_rec, font=("맑은 고딕", 9, "bold"), foreground="#20c997", wraplength=900)
        self.lbl_detail_rec.grid(row=2, column=1, columnspan=3, sticky="w", pady=(4, 0))

        # 두 번째 탭: 대용량·중복 분석 / 폴더 용량
        capacity = ttk.Frame(self.tabs)
        self.tabs.add(capacity, text=self._tr('tk_040', '대용량·중복 분석 / 폴더 용량'))
        analysis_toolbar = ttk.Frame(capacity)
        analysis_toolbar.pack(fill="x", pady=4)
        self.analysis_combo = self._choice(analysis_toolbar, self.analysis_mode,
            ("폴더 용량", "중복 파일", "대용량 파일", "대용량 폴더", "오래된 파일", "백업·과거 버전"),
            24, self.change_analysis)
        self.analysis_combo.pack(side="left", padx=6)
        ttk.Label(analysis_toolbar, text=self._tr('tk_041', '중복·크기·경과 시간은 불필요함의 증거가 아닙니다. 자동 선택하지 않습니다.'), foreground="#94a3b8").pack(side="left")

        analysis_table = ttk.Frame(capacity)
        analysis_table.pack(fill="both", expand=True)
        self.usage_tree = ttk.Treeview(analysis_table, columns=("path", "size", "modified", "state"), show="headings")
        for col, title, width in (("path", "전체 경로", 480), ("size", "용량", 130), ("modified", "수정 날짜", 160), ("state", "집계 상태 / 판별 근거", 520)):
            self.usage_tree.heading(col, text=self._label(title))
            self.usage_tree.column(col, width=width)
        self.usage_tree.pack(side="left", fill="both", expand=True)
        usage_scroll = ttk.Scrollbar(analysis_table, orient="vertical", command=self.usage_tree.yview)
        usage_scroll.pack(side="right", fill="y")
        self.usage_tree.configure(yscrollcommand=usage_scroll.set)
        analysis_xscroll = ttk.Scrollbar(capacity, orient="horizontal", command=self.usage_tree.xview)
        analysis_xscroll.pack(fill="x")
        self.usage_tree.configure(xscrollcommand=analysis_xscroll.set)
        self.tabs.bind("<<NotebookTabChanged>>", lambda _: self.render())

        # -------------------------------------------------------------
        # 7. 페이지네이션 바
        # -------------------------------------------------------------
        pages = ttk.Frame(outer)
        pages.pack(fill="x", pady=4)
        ttk.Button(pages, text=self._tr('tk_042', '◀ 이전 페이지'), command=lambda: self.move_page(-1)).pack(side="left")
        ttk.Label(pages, textvariable=self.page_label, font=("맑은 고딕", 9)).pack(side="left", padx=8)
        ttk.Button(pages, text=self._tr('tk_043', '다음 페이지 ▶'), command=lambda: self.move_page(1)).pack(side="left")
        ttk.Label(pages, text=self._tr('tk_044', '폴더 용량은 하위 포함 · 행 간 중복 합산 금지'), foreground="#94a3b8").pack(side="right")

        # -------------------------------------------------------------
        # 8. 하단 고정 작업 영역 (Action & Fixed Control Area)
        # -------------------------------------------------------------
        action_card = ttk.Frame(outer, padding=(4, 6, 4, 4))
        action_card.pack(fill="x")

        # 8-1. 요약 정보
        ttk.Label(action_card, textvariable=self.summary, wraplength=760, font=("맑은 고딕", 10, "bold"), foreground="#0dcaf0").pack(side="left")

        # 8-2. 액션 버튼
        self.remove = ttk.Button(action_card, text=self._tr('tk_045', '선택 항목 휴지통 이동…'), command=self.confirm, state="disabled")
        self.remove.pack(side="right")
        self.safe_remove = ttk.Button(action_card, text=self._tr('tk_046', '확정·승인 항목 전체 정리'), command=lambda: self.confirm(eligible_only=True), state="disabled")
        self.safe_remove.pack(side="right", padx=6)

        # 8-3. 하단 안전 안내 & 상태 라벨 & 로그 히스토리
        ttk.Label(outer, text=self._tr('tk_047', '💡 휴지통으로 안전하게 이동됩니다. 디스크 공간을 실제로 확보하려면 정리 후 Windows 휴지통을 비우세요.'),
                  foreground="#20c997", font=("맑은 고딕", 9)).pack(anchor="w", pady=(3, 2))
        ttk.Label(outer, textvariable=self.status, wraplength=1240, font=("맑은 고딕", 9)).pack(anchor="w", pady=(0, 3))

        history_header = ttk.Frame(outer)
        history_header.pack(fill="x")
        ttk.Label(history_header, text=self._tr('tk_048', '처리 및 건너뛰기 내역 (원본 경로 포함)'), font=("맑은 고딕", 8), foreground="#94a3b8").pack(side="left")
        ttk.Label(history_header, text=self._tr('tk_049', 'OneDrive 등 동기화 폴더는 안전을 위해 자동 정리에서 제외됩니다.'), font=("맑은 고딕", 8), foreground="#fd7e14").pack(side="right")

        self.history = tk.Text(outer, height=3, state="disabled", wrap="word", font=("Consolas", 8))
        self.history.pack(fill="x")

    def _tick_timer(self):
        """실시간 검사 경과 시간을 스톱워치 형태로 갱신하여 UI 멈춤 오해 방지"""
        try:
            if not self.window.winfo_exists():
                return
        except Exception:
            return
        if self.busy and self.scan_start_time > 0:
            elapsed = int(time.monotonic() - self.scan_start_time)
            mins, secs = divmod(elapsed, 60)
            self.scan_elapsed_str.set(f"{mins:02d}:{secs:02d}")
            try:
                self.scan_timer_id = self.window.after(200, self._tick_timer)
            except Exception:
                pass

    def filter_by_card(self, category_name):
        self.view_mode.set("파일 상세")
        self.filter.set(category_name)
        self.page = 0
        self.detail_ids = None
        self.change_filter()

    def on_search(self):
        self.page = 0
        self.render()

    def on_tree_select(self, event=None):
        focused = self.tree.focus()
        if focused in self.items:
            c = self.items[focused]
            self.detail_role.set(getattr(c, "role_desc", "") or c.category)
            self.detail_app.set(getattr(c, "app_hint", "") or "알 수 없음")
            self.detail_reason.set(getattr(c, "recommendation_reason", "") or c.reason)
            self.detail_impact.set(getattr(c, "impact_desc", "") or "확인 필요")
            saving_str = human_size(getattr(c, "net_saving", c.size))
            self.detail_rec.set(self._tr('tk_050', '{p0} (예상 절감: {p2})', p0=f"{getattr(c, 'recommendation', '') or '직접 확인 권장'}", p2=f'{saving_str}'))
            self.detail_saving.set(saving_str)
        elif focused in getattr(self, "summary_targets", {}):
            t_ids = self.summary_targets[focused]
            self.detail_role.set(self._tr('tk_051', '묶음 요약 ({p1}개 항목)', p1=f'{len(t_ids):,}'))
            self.detail_app.set("—")
            self.detail_reason.set(self._tr('tk_052', '더블 클릭하면 상세 목록으로 펼쳐집니다.'))
            self.detail_impact.set("—")
            self.detail_rec.set(self._tr('tk_053', '하위 항목을 개별 확인하거나 묶음으로 검토하세요.'))
            self.detail_saving.set("—")

    def note(self, text):
        self.history.configure(state="normal")
        self.history.insert("end", text + "\n")
        self.history.see("end")
        self.history.configure(state="disabled")

    def open_summary(self, _=None):
        iid = self.tree.focus()
        if not self.result or iid not in getattr(self, "summary_targets", {}):
            return
        if iid.startswith("section:") and _ is not None and _.type == tk.EventType.VirtualEvent:
            return
        self.detail_ids = self.summary_targets[iid]
        self.view_mode.set("파일 상세")
        self.page = 0
        self.render()

    def refresh_policies(self):
        if not self.result or self.busy:
            return
        base = self.result
        self.set_busy(True)
        self.status.set(self._tr('tk_054', '기존 분석에 승인 정책을 재검증 중… 전체 드라이브를 다시 탐색하지 않습니다.'))
        def work():
            try:
                context = SystemContext.collect()
                updated = replace(base, view_items={}, view_ids={}, summary_groups={})
                apply_decisions(updated, PolicyStore(self.policy_path), context)
                prepare_views(updated)
                self.messages.put(("context", context))
                self.messages.put(("scan", updated))
            except Exception as exc:
                self.messages.put(("error", str(exc)))
        self.detail_ids = None
        self.view_mode.set("그룹 요약")
        self.filter.set("전체")
        threading.Thread(target=work, daemon=True).start()

    def policy_dialog(self):
        if self.busy:
            return
        dialog = tk.Toplevel(self.window)
        dialog.title(self._tr('tk_055', '보존·폐기 정책 승인 및 취소'))
        dialog.geometry("920x820")
        dialog.transient(self.window)
        dialog.grab_set()
        body = ttk.Frame(dialog, padding=16)
        body.pack(fill="both", expand=True)
        kinds = {"프로젝트 과거 ZIP": "retention", "중복 사본": "duplicates",
                 "프로젝트 작업 산출물": "artifacts", "제거 프로그램 잔여물": "app_remnants", "선택 파일 폐기 기억": "file"}
        kind = tk.StringVar(value="프로젝트 과거 ZIP")
        project = tk.StringVar()
        scope = tk.StringVar(value=self.folder.get())
        keep = tk.StringVar()
        before = tk.StringVar(value=datetime.now().strftime("%Y-%m-%d"))
        retention_mode = tk.StringVar(value="지정한 백업만 폐기")
        keep_count = tk.StringVar(value="1")
        backup_paths = []
        app_name = tk.StringVar()
        acknowledged, history, removed = (tk.BooleanVar(value=False) for _ in range(3))
        targets = [self.items[i] for i in self.selected if self.items[i].safety == REVIEW]
        focused = self.tree.focus()
        if focused in self.items and self.items[focused].safety == REVIEW and self.items[focused] not in targets:
            targets.append(self.items[focused])
        if self.result:
            relations = list(self.result.relations.values())
            if focused in getattr(self, "summary_targets", {}):
                target_ids = self.summary_targets[focused]
                if target_ids:
                    scope.set(str(self.items[target_ids[0]].path.parent))
                relations = [self.result.relations[self.items[i].path] for i in target_ids if self.items[i].path in self.result.relations]
            relation = next((r for r in relations if r.project), None)
            if relation:
                project.set(str(relation.project))
        ttk.Label(body, text=self._tr('tk_058', '현재 원본은 항상 보존합니다. 백업 정책은 과거 복구 이력의 보존/폐기를 정하며 현재 소스·DB·설정은 이동하지 않습니다.'), wraplength=870).pack(anchor="w")
        kind_picker_frame = ttk.Frame(body)
        kind_picker_frame.pack(fill="x", pady=6)
        paths_panel = ttk.Frame(body)
        paths_panel.pack(fill="x")
        path_rows = {}
        def path_row(label, variable):
            row = ttk.Frame(paths_panel)
            row.pack(fill="x", pady=3)
            ttk.Label(row, text=self._label(label), width=26).pack(side="left")
            ttk.Entry(row, textvariable=variable).pack(side="left", fill="x", expand=True)
            def choose():
                path = filedialog.askdirectory(parent=dialog, mustexist=True, title=self._label(label))
                if path:
                    variable.set(path)
            ttk.Button(row, text=self._tr('tk_059', '선택'), command=choose).pack(side="left", padx=4)
            path_rows[label] = row
        path_row("현재 프로젝트 원본", project)
        path_row("정리 대상 폴더", scope)
        path_row("중복 원본 보존 폴더", keep)
        backup_panel = ttk.Frame(body)
        backup_panel.pack(fill="x", pady=4)
        line = ttk.Frame(backup_panel)
        line.pack(fill="x")
        self._choice(line, retention_mode,
                     ("지정한 백업만 폐기", "기준일 이전 백업 정리", "최신 N개 보존"), 28).pack(side="left")
        ttk.Label(line, text=self._tr('tk_060', '최신 보존 개수 (범위 정책)')).pack(side="left", padx=8)
        ttk.Spinbox(line, from_=1, to=1000, textvariable=keep_count, width=5).pack(side="left")
        backup_list = tk.Listbox(backup_panel, height=4, selectmode="extended", exportselection=False)
        backup_list.pack(fill="x", pady=4)
        preview = tk.StringVar()
        ttk.Label(backup_panel, textvariable=preview, wraplength=870).pack(anchor="w")
        def update_preview(*_):
            backups = [(p, self.result.relations[p]) for p in backup_paths] if self.result else []
            try:
                stats = {p: p.stat() for p, r in backups}
            except OSError:
                preview.set(self._tr('tk_061', '백업이 이동/변경되어 미리보기를 갱신할 수 없습니다. 다시 검색하세요.'))
                return
            chosen = set(backup_list.curselection())
            count = max(1, int(keep_count.get())) if keep_count.get().isdigit() else 1
            kept = {p for p, r in sorted(backups, key=lambda pair: (stats[pair[0]].st_mtime_ns, str(pair[0])), reverse=True)[:count]}
            total = 0
            eligible = 0
            for i, (path, relation) in enumerate(backups):
                accept = i in chosen if retention_mode.get() == "지정한 백업만 폐기" else path not in kept
                if retention_mode.get() == "기준일 이전 백업 정리":
                    try:
                        boundary = datetime.strptime(before.get(), "%Y-%m-%d").timestamp()
                        accept &= max(stats[path].st_mtime, relation.latest_archive) < boundary
                    except ValueError:
                        accept = False
                accept &= relation.complete and (history.get() or not (relation.changed or relation.unique))
                if accept:
                    eligible += 1
                    total += stats[path].st_size
            preview.set(self._tr('tk_062', '현재 원본: 보호 · 분석된 백업 {p1}개 · 정책 조건 예상 {p3}개 / {p5}\n지정 모드는 선택한 ZIP에만 적용합니다. 범위 모드는 다음 검색의 같은 프로젝트·보관 폴더에도 재사용합니다. 저장 시 재검증합니다.', p1=f'{len(backups)}', p3=f'{eligible}', p5=f'{human_size(total)}'))
        def load_backups(*_):
            backup_list.delete(0, "end")
            backup_paths.clear()
            if self.result and project.get():
                for path, relation in self.result.relations.items():
                    if relation.project == absolute(project.get()) and path.parent == absolute(scope.get()):
                        backup_paths.append(path)
                        try:
                            size = human_size(path.stat().st_size)
                        except OSError:
                            size = "접근 불가"
                        backup_list.insert("end", f"{path.name} · {size} · 차이 {relation.changed} / 고유 {relation.unique} · {'비교 완료' if relation.complete else '보류'}")
            update_preview()
        row = ttk.Frame(body)
        row.pack(fill="x", pady=5)
        ttk.Label(row, text=self._tr('tk_063', '이 날짜 이전만 (YYYY-MM-DD)')).pack(side="left")
        ttk.Entry(row, textvariable=before, width=14).pack(side="left", padx=6)
        app_label = ttk.Label(row, text=self._tr('tk_064', '제거한 프로그램 이름'))
        app_entry = ttk.Entry(row, textvariable=app_name)
        history_box = ttk.Checkbutton(body, text=self._tr('tk_065', '이 정책 범위의 과거 차이·고유 자료를 포함한 백업 복구 이력도 폐기합니다 (현재 원본은 보존)'), variable=history)
        history_box.pack(anchor="w", pady=5)
        removed_box = ttk.Checkbutton(body, text=self._tr('tk_066', '잔여물 정책: 지정한 프로그램을 제거했음을 직접 확인했습니다'), variable=removed)
        other_info = ttk.Label(body, text=self._tr('tk_067', '선택 파일 기억 대상 {p1}개 · 내용이 같을 때만 적용\n중복 정책은 보존 폴더 필수 · 잔여물은 설치/실행 조회 불완전 시 미적용', p1=f'{len(targets)}'), wraplength=870)
        other_info.pack(anchor="w", pady=4)
        ttk.Checkbutton(body, text=self._tr('tk_068', '위 유형·경로·보존 기준을 확인했으며 해당 범위의 폐기를 승인합니다'), variable=acknowledged).pack(anchor="w")
        message = tk.StringVar()
        ttk.Label(body, textvariable=message, wraplength=870).pack(anchor="w", pady=5)
        buttons = ttk.Frame(body)
        buttons.pack(fill="x", pady=6)
        def approve():
            if not acknowledged.get():
                message.set(self._tr('tk_069', '폐기 범위와 보존 기준을 먼저 확인해 주세요.'))
                return
            selected_kind = kinds[kind.get()]
            values = (project.get(), scope.get(), keep.get(), before.get(), app_name.get(), history.get(), removed.get())
            mode = {"지정한 백업만 폐기": "selected", "기준일 이전 백업 정리": "before", "최신 N개 보존": "keep_latest"}[retention_mode.get()]
            chosen_backups = [backup_paths[i] for i in backup_list.curselection()]
            count_value = keep_count.get()
            def save():
                try:
                    store = PolicyStore(self.policy_path)
                    p, s, k, date, name, discard, rem = values
                    if selected_kind == "retention":
                        store.approve_retention(p, s, mode=mode, archives=chosen_backups if mode == "selected" else (),
                            before=date, keep_latest=0 if mode == "selected" else int(count_value),
                            discard_differences=discard, relations=self.result.relations if self.result else None)
                    elif selected_kind == "file":
                        if not targets or not self.result:
                            raise ValueError("상세 목록에서 폐기할 불확실 파일을 먼저 선택하세요")
                        store.approve_files(targets, self.result.root)
                    else:
                        store.approve_scope(selected_kind, s, date, project=p, keep_root=k, app_name=name, removed=rem)
                    self.messages.put(("policy_saved", None))
                except Exception as exc:
                    self.messages.put(("error", str(exc)))
            dialog.destroy()
            self.set_busy(True)
            self.status.set(self._tr('tk_070', '승인 범위와 파일 내용을 확인하여 정책 저장 중…'))
            threading.Thread(target=save, daemon=True).start()
        ttk.Button(buttons, text=self._tr('tk_071', '승인 저장 후 기존 결과에 적용'), command=approve).pack(side="left")
        ttk.Button(buttons, text=self._tr('tk_072', '닫기'), command=dialog.destroy).pack(side="right")
        ttk.Separator(body).pack(fill="x", pady=8)
        store = PolicyStore(self.policy_path)
        ttk.Label(body, text=self._tr('tk_073', '저장된 정책 (선택하여 승인 취소)')).pack(anchor="w")
        listing = tk.Listbox(body, height=4)
        listing.pack(fill="both", expand=True)
        for rule in store.rules:
            status = self.result.policy_status.get(rule["id"], {}) if self.result else {}
            blockers = "; ".join(f"{reason} {count}개" for reason, count in status.get("blocked", {}).items())
            listing.insert("end", f"{policy_label(rule)} / 적용 {status.get('count', 0)}개 {human_size(status.get('size', 0))}" + (" / 미적용: " + blockers if blockers else ""))
        def revoke():
            indices = listing.curselection()
            if indices:
                try:
                    store.revoke(store.rules[indices[0]]["id"])
                    dialog.destroy()
                    self.refresh_policies()
                except Exception as exc:
                    message.set(str(exc))
        ttk.Button(body, text=self._tr('tk_074', '선택 정책 승인 취소'), command=revoke).pack(anchor="w", pady=5)
        def show_kind(*_):
            is_backup = kinds[kind.get()] == "retention"
            for label, frame in path_rows.items():
                frame.pack_forget()
            for label in (("현재 프로젝트 원본", "정리 대상 폴더") if is_backup else
                          ("정리 대상 폴더", "중복 원본 보존 폴더") if kinds[kind.get()] == "duplicates" else
                          ("현재 프로젝트 원본", "정리 대상 폴더") if kinds[kind.get()] == "artifacts" else ("정리 대상 폴더",)):
                path_rows[label].pack(fill="x", pady=3)
            if is_backup:
                backup_panel.pack(fill="x", pady=4, before=row)
            else:
                backup_panel.pack_forget()
            for widget in (app_label, app_entry, removed_box, other_info):
                widget.pack_forget()
            if kinds[kind.get()] == "app_remnants":
                app_label.pack(side="left", padx=6)
                app_entry.pack(side="left", fill="x", expand=True)
                removed_box.pack(anchor="w", before=buttons)
            if not is_backup:
                other_info.pack(anchor="w", pady=4, before=buttons)
        project.trace_add("write", load_backups)
        scope.trace_add("write", load_backups)
        for variable in (retention_mode, keep_count, before, history):
            variable.trace_add("write", update_preview)
        backup_list.bind("<<ListboxSelect>>", update_preview)
        self._choice(kind_picker_frame, kind, tuple(kinds), 35, show_kind).pack(anchor="w")
        if project.get() and self.result:
            first = next((p for p, r in self.result.relations.items() if r.project == absolute(project.get())), None)
            if first:
                scope.set(str(first.parent))
        load_backups()
        show_kind()
        self.window.wait_window(dialog)

    def choose(self):
        chosen = filedialog.askdirectory(title=self._tr('tk_075', '검색할 폴더 선택'), mustexist=True)
        if chosen:
            self.set_root(chosen)

    def set_root(self, chosen):
        if self.busy:
            return
        self.folder.set(chosen)
        self.result = None
        self.items.clear()
        self.selected.clear()
        self.page = self.folder_page = 0
        self.detail_ids = None
        self.view_mode.set("그룹 요약")
        self.filter.set("전체")
        self.scan_current_path.set(self._tr('tk_076', '검사 대상 설정됨: {p1}', p1=f'{chosen}'))
        self.render()
        self.status.set(self._tr('tk_077', '검색 범위를 선택했습니다. [검사 시작] 버튼을 누르세요.'))

    def cancel_scan(self):
        self.cancel.set()
        self.scan_status_badge.set(self._tr('tk_078', '⚠️ 취소 처리 중…'))
        self.badge_lbl.configure(foreground="#ffc107")
        self.scan_phase_str.set(self._tr('tk_079', '진행 중인 파일 안전 대기 중'))
        self.status.set(self._tr('tk_080', '검색 취소 요청 중… 부분 결과는 정리 대상으로 사용하지 않습니다.'))

    def set_busy(self, busy, scanning=False):
        self.busy = busy
        for widget in (self.pick, self.search, self.select_all, self.clear, self.policy_button):
            widget.configure(state="disabled" if busy else "normal")
        self.combo.configure(state="disabled" if busy else "readonly")
        self.analysis_combo.configure(state="disabled" if busy else "readonly")
        self.drives.configure(state="disabled" if busy else "readonly")
        self.mode_combo.configure(state="disabled" if busy else "readonly")
        self.stop.configure(state="normal" if busy and scanning else "disabled")
        if busy:
            self.progress.configure(mode="indeterminate")
            self.progress.start(10)
        else:
            self.progress.stop()
        self.update_summary()

    def start_scan(self):
        if self.busy:
            return
        if not self.folder.get():
            messagebox.showinfo(self._tr('tk_081', '폴더 선택'), self._tr('tk_082', '먼저 검색할 폴더를 선택하세요.'))
            return
        root = Path(self.folder.get())
        self.result = None
        self.items.clear()
        self.selected.clear()
        self.page = self.folder_page = 0
        self.detail_ids = None
        self.view_mode.set("그룹 요약")
        self.filter.set("전체")
        self.render()
        self.cancel.clear()
        self.set_busy(True, True)

        # 실시간 진행 패널 초기화 및 스톱워치 타이머 가동
        self.scan_start_time = time.monotonic()
        self.scan_status_badge.set(self._tr('tk_083', '● 파일 검사 중'))
        self.badge_lbl.configure(foreground="#0dcaf0")
        self.scan_phase_str.set(self._tr('tk_084', '파일 목록 및 디렉터리 분석'))
        self.scan_files_str.set(self._tr('tk_085', '0개'))
        self.scan_folders_str.set(self._tr('tk_086', '0개'))
        self.scan_cands_str.set(self._tr('tk_087', '0개'))
        self.scan_bytes_str.set("0.0 B")
        self.scan_elapsed_str.set("00:00")
        self.scan_current_path.set(self._tr('tk_088', '검사 대상 탐색 중: {p1}', p1=f'{root}'))
        self._tick_timer()

        self.status.set(self._tr('tk_089', '읽기 전용 검색 중… 보호 파일과 접근 불가 폴더는 건너뜁니다.'))

        def work():
            try:
                context = SystemContext.collect()
                result = scan(root, self.cancel, lambda p: self.messages.put(("progress", p)),
                              policy_store=PolicyStore(self.policy_path), system_context=context)
                self.messages.put(("context", context))
                self.messages.put(("scan", result))
            except Exception as exc:
                self.messages.put(("error", str(exc)))
        threading.Thread(target=work, daemon=True).start()

    def change_filter(self, _=None):
        self.page = 0
        self.detail_ids = None
        self.view_mode.set("파일 상세")
        self.render()

    def change_mode(self, _=None):
        if self.view_mode.get() == "그룹 요약":
            self.detail_ids = None
            self.filter.set("전체")
            self.page = 0
        self.render()

    def change_analysis(self, _=None):
        self.folder_page = 0
        self.render()

    def filtered_items(self):
        if self.detail_ids is not None:
            items = self.detail_ids
        else:
            choice = self.filter.get()
            if self.result and self.result.view_ids:
                items = self.result.view_ids.get(choice, [])
            else:
                items = [i for i, c in self.items.items() if choice in ("전체", c.category, c.safety, getattr(c, "status_v2", ""))]

        query = getattr(self, "search_query", None)
        if query and query.get().strip():
            q = query.get().strip().lower()
            return [i for i in items if i in self.items and (
                q in self.items[i].path.name.lower() or
                q in str(self.items[i].path).lower() or
                q in self.items[i].reason.lower() or
                q in getattr(self.items[i], "role_desc", "").lower()
            )]
        return items

    def analysis_rows(self):
        if not self.result:
            return []
        mode = self.analysis_mode.get()
        return self.result.folders if mode == "폴더 용량" else self.result.analysis_views.get(mode, [])

    def move_page(self, delta):
        if self.tabs.index(self.tabs.select()) == 1:
            total = len(self.analysis_rows())
            max_page = max(0, (total - 1) // self.page_size)
            self.folder_page = max(0, min(self.folder_page + delta, max_page))
        else:
            total = len(self.filtered_items())
            max_page = max(0, (total - 1) // self.page_size)
            self.page = max(0, min(self.page + delta, max_page))
        self.render()

    def render(self):
        self.tree.delete(*self.tree.get_children())
        filtered = self.filtered_items()
        self.page = min(self.page, max(0, (len(filtered) - 1) // self.page_size))
        summary_mode = self.view_mode.get() == "그룹 요약" and self.filter.get() == "전체"
        self.page_ids = filtered[self.page * self.page_size:(self.page + 1) * self.page_size]
        summaries = {}
        self.summary_targets = {}

        if summary_mode and self.result:
            for section_key, section in self.result.summary_sections.items():
                sid = "section:" + section_key
                self.summary_targets[sid] = section["ids"]
                explanation = ("최종 확인 후 일괄 휴지통 이동" if section_key == "auto" else
                               "저장한 보존 정책을 재검증하여 일괄 선택" if section_key == "policy" else
                               "대용량은 불필요함의 증거가 아님 · 미승인 정리 금지" if section_key == "large" else
                               "보류/보호 별도 집계 · 펼치면 유형별 요약, 개별 상세는 선택해서 열기")
                self.tree.insert("", "end", iid=sid, text=section["label"],
                                 values=("", section["status"], f"{section['count']:,}개", "", "", human_size(section["size"]), "", explanation),
                                 open=False)
            for number, (group_key, group) in enumerate(self.result.summary_groups.items()):
                gid = "summary:" + str(number)
                summaries[group_key] = gid
                self.summary_targets[gid] = group["ids"]
                section_key = group["section"]
                self.tree.insert("section:" + section_key, "end", iid=gid, text=group["label"],
                                 values=("", group["status"], f"{group['count']:,}개", "", "", human_size(group["size"]), "", group["reason"]),
                                 open=False)
            self.summary_keys = list(self.result.summary_groups)
            self.page_ids = filtered[:self.page_size]

        group_ids = {}
        for iid in self.page_ids:
            candidate = self.items[iid]
            reason = candidate.reason + (" · " + candidate.details if candidate.details else "")
            if candidate.safety == SAFE:
                reason += (" · 완성 EXE의 동일 내장 PKG와 빌드 기록 검증" if candidate.evidence.startswith("pyinstaller-pkg:") else
                           " · 표준 pytest 캐시·테스트 소스 검증" if candidate.path.name == ".pytest_cache" else " · 원본 .py와 현재 Python 캐시 헤더 확인")
            if in_onedrive(candidate.path):
                reason += " · OneDrive 삭제 동기화 주의"
            parent = ""
            if summary_mode:
                parent = summaries.get(self.result.summary_for_id.get(iid), "")
            elif candidate.safety == REVIEW:
                group = (candidate.category, str(candidate.path.parent))
                if group not in group_ids:
                    group_id = "group:" + str(len(group_ids))
                    group_ids[group] = group_id
                    count, size = self.result.review_groups.get(group, (1, candidate.size)) if self.result else (1, candidate.size)
                    self.tree.insert("", "end", iid=group_id, text=f"{candidate.category} / {candidate.path.parent}",
                                     values=("", REVIEW, f"{count}개", "", "", human_size(size), "", "묶음 검토 · 자동 선택 안 함"), open=True)
                parent = group_ids[group]
            self.tree.insert(parent, "end", iid=iid, values=("—" if candidate.safety == PROTECTED else "☑" if iid in self.selected else "☐", candidate.safety, candidate.category,
                candidate.path.name, str(candidate.path), human_size(candidate.size),
                datetime.fromtimestamp(candidate.modified).strftime("%Y-%m-%d %H:%M:%S") if candidate.modified else "확인 불가", reason),
                tags=({SAFE: "safe", POLICY: "policy", REVIEW: "review", PROTECTED: "protected"}[candidate.safety],))

        self.usage_tree.delete(*self.usage_tree.get_children())
        folders = self.analysis_rows()
        self.folder_page = min(self.folder_page, max(0, (len(folders) - 1) // self.page_size))
        for usage in folders[self.folder_page * self.page_size:(self.folder_page + 1) * self.page_size]:
            state = ("일부 집계 (제외 경로 있음)" if usage.incomplete else "집계 완료 · 하위 포함") if self.analysis_mode.get() == "폴더 용량" else f"[{usage.safety}] {usage.reason}"
            self.usage_tree.insert("", "end", values=(str(usage.path), human_size(usage.size),
                datetime.fromtimestamp(usage.modified).strftime("%Y-%m-%d %H:%M:%S") if usage.modified else "확인 불가", state))

        folder_tab = self.tabs.index(self.tabs.select()) == 1
        count, page = (len(folders), self.folder_page) if folder_tab else (len(filtered), self.page)
        self.page_label.set(self._tr('tk_090', '4개 결과 · {p1}개 유형 그룹 · 펼치면 요약, 두 번 클릭하면 상세', p1=f'{len(summaries)}') if summary_mode and not folder_tab else
                            self._tr('tk_091', '{p0}/{p2} 페이지 · 총 {p4}개', p0=f'{page + 1}', p2=f'{max(1, (count + self.page_size - 1) // self.page_size)}', p4=f'{count:,}'))
        self.update_summary()

    def update_summary(self):
        size = sum(self.items[i].size for i in self.selected if i in self.items)
        net_saving = sum(getattr(self.items[i], "net_saving", self.items[i].size) for i in self.selected if i in self.items)

        # 중복 파일 그룹별 선택 분석 (모든 사본이 다 선택되었는지 검사)
        all_dups_selected = False
        if self.result and self.result.duplicates and self.selected:
            selected_paths = {self.items[i].path for i in self.selected if i in self.items}
            for group in self.result.duplicates:
                if len(group.members) > 1 and len(selected_paths) >= len(group.members):
                    g_paths = {m.path for m in group.members}
                    if g_paths.issubset(selected_paths):
                        all_dups_selected = True
                        break

        # 휴지통 이동 용량과 실제 디스크 확보 예상 공간 분리 표기
        self.summary.set(self._tr('tk_092', '선택 {p1}개 · 휴지통 이동: {p3} (임시 보관) | 실제 디스크 확보 예상: {p5} (순 절감)', p1=f'{len(self.selected):,}', p3=f'{human_size(size)}', p5=f'{human_size(net_saving)}'))
        if self.result:
            self.summary.set(
                self._tr('tk_093', '검색 {p1}개 · 안전 {p3}개 / {p5} · 정책 {p7}개 / {p9}\n보류 {p11}개 · 보호 {p13}항목 · 선택 {p15}개 [휴지통 이동: {p17} / 실제 디스크 확보 예상: {p19}]', p1=f'{self.result.files_seen:,}', p3=f'{len(self.result.safe_ids):,}', p5=f'{human_size(self.result.safe_bytes)}', p7=f'{len(self.result.approved_ids):,}', p9=f'{human_size(self.result.approved_bytes)}', p11=f'{len(self.result.view_ids.get(REVIEW, [])):,}', p13=f'{len(self.result.view_ids.get(PROTECTED, [])):,}', p15=f'{len(self.selected):,}', p17=f'{human_size(size)}', p19=f'{human_size(net_saving)}')
            )
            # 대시보드 카드 통계 갱신
            if hasattr(self.result, "dashboard_v2") and self.result.dashboard_v2:
                dash = self.result.dashboard_v2
                s = dash.get("safe", {})
                r = dash.get("review", {})
                a = dash.get("analysis", {})
                p = dash.get("protected", {})
                self.card_safe_txt.set(f"{s.get('count', 0):,}개 · {human_size(s.get('size', 0))}")
                self.card_review_txt.set(f"{r.get('count', 0):,}개 · {human_size(r.get('net_saving', 0))} 절감")
                self.card_analysis_txt.set(f"{a.get('count', 0):,}개 · {human_size(a.get('size', 0))}")
                self.card_protected_txt.set(f"{p.get('count', 0):,}개 · {human_size(p.get('size', 0))}")

        if all_dups_selected:
            self.status.set(self._tr('tk_094', '⚠️ 주의/차단: 중복 그룹의 모든 사본(원본 후보 포함)이 선택되어 정리가 차단됩니다. 보존할 사본 1개 이상을 선택 해제하세요.'))
            self.remove.configure(state="disabled")
        else:
            self.remove.configure(state="normal" if self.selected and not self.busy else "disabled")
        self.safe_remove.configure(state="normal" if not self.busy and self.result and (self.result.safe_ids or self.result.approved_ids) else "disabled")

    def toggle(self, iid):
        if self.busy or iid not in self.items or self.items[iid].safety == PROTECTED:
            return
        if iid in self.selected:
            self.selected.remove(iid)
        else:
            self.selected.add(iid)
        self.tree.set(iid, "check", "☑" if iid in self.selected else "☐")
        self.update_summary()

    def click(self, event):
        if self.tree.identify_column(event.x) == "#1":
            self.toggle(self.tree.identify_row(event.y))

    def space(self, _):
        self.toggle(self.tree.focus())
        return "break"

    def select_visible(self):
        if self.busy:
            return
        def visible(iid):
            parent = self.tree.parent(iid)
            while parent:
                if not self.tree.item(parent, "open"):
                    return False
                parent = self.tree.parent(parent)
            return True
        self.selected.update(i for i in self.page_ids if self.items[i].safety != PROTECTED
                             and not in_onedrive(self.items[i].path)
                             and visible(i))
        self.render()

    def clear_selection(self):
        self.selected.clear()
        self.render()

    def confirm(self, safe_only=False, eligible_only=False):
        if self.busy or not self.result:
            return
        ids = (self.result.safe_ids | self.result.approved_ids) if eligible_only else self.result.safe_ids if safe_only else self.selected
        selected = [self.items[i] for i in sorted(ids, key=int) if self.items[i].safety != PROTECTED]
        if not selected:
            return

        # 중복 파일 그룹 전체 선택 시 실제 정리 실행 차단
        if self.result and self.result.duplicates:
            selected_paths = {c.path for c in selected}
            for group in self.result.duplicates:
                if len(group.members) > 1 and len(selected_paths) >= len(group.members):
                    g_paths = {m.path for m in group.members}
                    if g_paths.issubset(selected_paths):
                        messagebox.showerror(
                            self._tr('tk_095', '중복 그룹 전체 선택 정리 차단'),
                            self._tr('tk_096', '중복 파일 그룹({p1}개)의 모든 파일이 선택되어 있습니다.\n\n최소 1개의 보존 사본(또는 원본 후보)을 남겨두어야 안전하게 정리할 수 있습니다.\n보존할 사본의 선택을 해제한 후 다시 시도하세요.', p1=f'{len(group.members)}'),
                            parent=self.window
                        )
                        return

        root = self.result.root
        dialog = tk.Toplevel(self.window)
        dialog.title(self._tr('tk_097', '원본 경로 및 선택 목록 재확인'))
        dialog.geometry("900x540")
        dialog.transient(self.window)
        dialog.grab_set()
        warning = self._tr("tk_approval_sync", "\n⚠️ OneDrive 등 동기화 경로 포함: 클라우드와 다른 기기에도 삭제가 동기화될 수 있습니다.") if any(in_onedrive(c.path) for c in selected) else ""
        mode = (self._tr("tk_approval_safe", "안전 항목만") if safe_only
                else self._tr("tk_approval_selected", "선택 항목"))
        total_size = sum(c.size for c in selected)
        total_net = sum(getattr(c, "net_saving", c.size) for c in selected)
        ttk.Label(dialog, text=self._tr('tk_098', '검색 원본: {p1}\n{p3} {p5}개\n• 휴지통 이동 용량 (임시 보관): {p7}\n• 실제 디스크 확보 예상 (휴지통 비운 후 순 절감): {p9}\n아래 항목만 휴지통으로 이동합니다. 검토 항목은 내용을 직접 확인하세요.{p11}', p1=f'{root}', p3=f'{mode}', p5=f'{len(selected)}', p7=f'{human_size(total_size)}', p9=f'{human_size(total_net)}', p11=f'{warning}'), wraplength=860).pack(anchor="w", padx=16, pady=14)
        listing = tk.Text(dialog, wrap="word")
        listing.pack(fill="both", expand=True, padx=16)
        listing.insert("end", "".join(f"[{self._label(c.safety)} / {self._label(c.category)}] {c.path}\n    {human_size(c.size)} · {c.reason} · {c.details}\n" for c in selected))
        listing.configure(state="disabled")
        acknowledged = tk.BooleanVar(value=False)
        review_items = [c for c in selected if c.safety == REVIEW]
        review_ack = tk.BooleanVar(value=False)
        button_row = ttk.Frame(dialog, padding=16)
        button_row.pack(fill="x")

        def update_proceed_state():
            can_proceed = acknowledged.get() and (not review_items or review_ack.get())
            proceed.configure(state="normal" if can_proceed else "disabled")

        ack_cb = ttk.Checkbutton(button_row, text=self._tr('tk_099', '원본 경로와 선택 목록을 확인했습니다'), variable=acknowledged,
                                 command=update_proceed_state)
        ack_cb.pack(side="left")
        if review_items:
            ttk.Checkbutton(button_row, text=self._tr('tk_100', '검토 항목({p1}개) 폐기 승인', p1=f'{len(review_items)}'), variable=review_ack,
                            command=update_proceed_state).pack(side="left", padx=8)

        def execute():
            if not acknowledged.get():
                return
            to_recycle = list(selected)
            if self.result and self.result.duplicates:
                selected_paths_set = {c.path for c in to_recycle}
                for group in self.result.duplicates:
                    if len(group.members) > 1 and all(m.path in selected_paths_set for m in group.members):
                        messagebox.showerror(
                            self._tr('tk_101', '정리 실행 차단'),
                            self._tr('tk_102', '중복 그룹({p1}개 전체 선택됨)의 모든 파일이 정리 대상에 포함되어 있습니다.\n\n원본 데이터 보존을 위해 최소 1개의 사본을 남겨야 합니다.', p1=f'{len(group.members)}'),
                            parent=dialog
                        )
                        return
            if review_items:
                if not review_ack.get():
                    messagebox.showinfo(self._tr('tk_103', '검토 항목 승인 필요'), self._tr('tk_104', '선택한 사용자 검토 항목({p1}개)의 폐기 승인 체크박스를 선택하세요.', p1=f'{len(review_items)}'), parent=dialog)
                    return
                try:
                    store = PolicyStore(self.policy_path)
                    store.approve_files(review_items, root)
                    promoted = {c.path: replace(c, safety=POLICY) for c in review_items}
                    to_recycle = [promoted.get(c.path, c) for c in selected]
                except Exception as exc:
                    messagebox.showerror(self._tr('tk_105', '승인 저장 실패'), self._tr('tk_106', '검토 항목 승인 중 오류가 발생했습니다: {p1}', p1=f'{exc}'), parent=dialog)
                    return
            elif any(c.safety not in {SAFE, POLICY} for c in selected):
                messagebox.showinfo(self._tr('tk_107', '정책 승인 필요'), self._tr('tk_108', '판단 불확실 항목은 먼저 그룹·선택 정책으로 폐기를 승인하세요.'), parent=dialog)
                return
            try:
                self.log = AuditLog(self.log_path)
            except OSError as exc:
                messagebox.showerror(self._tr('tk_109', '로그 생성 실패'), self._tr('tk_110', '이동을 시작하지 않았습니다.\n{p1}', p1=f'{exc}'), parent=dialog)
                return
            dialog.destroy()
            self.set_busy(True)
            self.status.set(self._tr('tk_111', '원본 상태를 재검증하고 선택 항목을 휴지통으로 이동 중…'))
            scanned = self.result

            def work():
                try:
                    try:
                        free_before = shutil.disk_usage(root.anchor).free
                    except OSError:
                        free_before = None
                    outcomes = recycle_selected(root, to_recycle, self.log, safe_only=safe_only, require_approval=True)
                    try:
                        free_after = shutil.disk_usage(root.anchor).free
                    except OSError:
                        free_after = None
                    metrics = (sum(c.size for c, status, detail in outcomes if status == "성공"),
                               free_after - free_before if free_before is not None and free_after is not None else None)
                    moved = {c.path for c, status, detail in outcomes if status == "성공"}
                    updated = scanned
                    if moved:
                        updated = replace(scanned, candidates=[c for c in scanned.candidates if c.path not in moved],
                                          protected=list(scanned.protected), folders=[], findings=[], duplicates=[],
                                          decision_base=tuple(c for c in scanned.decision_base if c.path not in moved))
                        prepare_views(updated)
                    self.messages.put(("recycle", (outcomes, updated, metrics)))
                except Exception as exc:
                    self.messages.put(("error", str(exc)))
            threading.Thread(target=work, daemon=True).start()

        ttk.Button(button_row, text=self._tr('tk_112', '취소'), command=dialog.destroy).pack(side="right")
        proceed = ttk.Button(button_row, text=self._tr('tk_113', '확인한 항목 휴지통 이동'), command=execute, state="disabled")
        proceed.pack(side="right", padx=8)
        dialog.bind("<Escape>", lambda _: dialog.destroy())
        self.window.wait_window(dialog)

    def poll(self):
        try:
            if not self.window.winfo_exists():
                return
        except Exception:
            return
        try:
            while True:
                kind, payload = self.messages.get_nowait()
                if kind == "context":
                    self.context = payload
                elif kind == "policy_saved":
                    self.set_busy(False)
                    self.refresh_policies()
                elif kind == "progress":
                    if not self.cancel.is_set():
                        phase = payload.get("phase", "scan")
                        files_cnt = payload.get("files", 0)
                        folders_cnt = payload.get("folders", 0)
                        bytes_cnt = payload.get("bytes", 0)
                        cands_cnt = payload.get("candidates", 0)
                        path_str = payload.get("path", "")

                        self.scan_files_str.set(self._tr('tk_114', '{p0}개', p0=f'{files_cnt:,}'))
                        self.scan_folders_str.set(self._tr('tk_115', '{p0}개', p0=f'{folders_cnt:,}'))
                        self.scan_cands_str.set(self._tr('tk_116', '{p0}개', p0=f'{cands_cnt:,}'))
                        self.scan_bytes_str.set(human_size(bytes_cnt))
                        self.scan_current_path.set(f"{path_str[-110:]}")

                        if phase == "sha256" and payload.get("total"):
                            self.progress.stop()
                            value = min(100.0, 100.0 * bytes_cnt / payload["total"])
                            self.progress.configure(mode="determinate", maximum=100.0, value=value)
                            phase_desc = f"SHA-256 중복 해시 비교 ({value:.1f}%)"
                            self.scan_phase_str.set(phase_desc)
                            text = f"SHA-256 비교 {value:.1f}% (해시 대상 바이트 기준)"
                        else:
                            if str(self.progress.cget("mode")) != "indeterminate":
                                self.progress.configure(mode="indeterminate")
                                self.progress.start(10)
                            phase_desc = "파일 목록 및 디렉터리 분석" if phase == "scan" else "판별 근거 정리"
                            self.scan_phase_str.set(phase_desc)
                            text = "파일 탐색" if phase == "scan" else "판별 근거 정리"
                        self.status.set(self._tr('tk_117', '{p0} · 파일 {p2}개 / 폴더 {p4}개 · {p6} · {p8}', p0=f'{text}', p2=f'{files_cnt:,}', p4=f'{folders_cnt:,}', p6=f'{human_size(bytes_cnt)}', p8=f'{path_str[-120:]}'))
                elif kind == "scan":
                    self.progress.stop()
                    self.result = payload
                    self.items = payload.view_items
                    if payload.cancelled:
                        self.items.clear()
                        self.scan_status_badge.set(self._tr('tk_118', '🛑 검사 취소됨'))
                        self.badge_lbl.configure(foreground="#ffc107")
                        self.scan_phase_str.set(self._tr('tk_119', '사용자에 의해 취소됨'))
                    else:
                        self.scan_status_badge.set(self._tr('tk_120', '✅ 검사 완료'))
                        self.badge_lbl.configure(foreground="#20c997")
                        cands_total = len(payload.safe_ids | payload.approved_ids | set(payload.view_ids.get(REVIEW, [])))
                        self.scan_phase_str.set(self._tr('tk_121', '분석 완료 (정리 후보 {p1}개 발견)', p1=f'{cands_total:,}'))
                        self.scan_cands_str.set(self._tr('tk_122', '{p0}개', p0=f'{cands_total:,}'))
                        self.scan_current_path.set(self._tr('tk_123', '검사가 성공적으로 완료되었습니다.'))
                    self.selected = set(payload.safe_ids | payload.approved_ids)
                    self.set_busy(False)
                    self.render()
                    self.status.set(self._tr('tk_124', '검색 취소됨. 다시 검색하세요.') if payload.cancelled else
                                    self._tr('tk_125', '검색 완료: 확정 {p1}개 · 정책 승인 {p3}개 자동 선택 · 불확실 {p5}개 선택 해제 · 보호 {p7}개 · 제외/분석 오류 {p9}개', p1=f'{len(payload.safe_ids):,}', p3=f'{len(payload.approved_ids):,}', p5=f'{len(payload.view_ids.get(REVIEW, [])):,}', p7=f'{len(payload.protected):,}', p9=f'{len(payload.skipped):,}'))
                    for note in payload.context_notes:
                        self.note("[판별 문맥] " + note)
                    for path, reason in payload.skipped[:200]:
                        self.note(self._tr('tk_126', '[검색 제외] {p1} — {p3}', p1=f'{path}', p3=f'{reason}'))
                    if len(payload.skipped) > 200:
                        self.note(self._tr('tk_127', '검색 제외 내역은 화면에 처음 200개만 표시합니다. 전체 {p1}개이며 폴더 용량은 일부 집계로 표시됩니다.', p1=f'{len(payload.skipped):,}'))
                elif kind == "recycle":
                    payload, updated, metrics = payload
                    success = 0
                    for candidate, status, detail in payload:
                        self.note(f"[{status}] {candidate.path} — {detail}")
                        if status == "성공":
                            success += 1
                    self.selected.clear()
                    self.result = updated
                    self.items = updated.view_items
                    self.detail_ids = None
                    if success:
                        self.note(self._tr('tk_128', '파일 이동으로 용량·해시 분석이 만료되었습니다. 최신 근거는 다시 검색하세요.'))
                    self.set_busy(False)
                    self.render()
                    change = "측정 불가" if metrics[1] is None else f"{metrics[1]:+,} B"
                    audit_status = f"처리 완료: 성공 {success}개 · 실패/미처리 {len(payload) - success}개 · 휴지통 이동 {human_size(metrics[0])} · 실제 드라이브 여유 변화 {change} (다른 작업 영향 포함) · 로그: {self.log_path}"
                    self.status.set(self._tr('tk_129', '처리 완료: 성공 {p1}개 · 실패/미처리 {p3}개 · 휴지통 이동 {p5} · 실제 드라이브 여유 변화 {p7} (다른 작업 영향 포함) · 로그: {p9}', p1=f'{success}', p3=f'{len(payload) - success}', p5=f'{human_size(metrics[0])}', p7=f'{change}', p9=f'{self.log_path}'))
                    try:
                        self.log.write("일괄 처리 용량", self.result.root, "완료", audit_status)
                    except OSError as exc:
                        self.note("[용량 로그 실패] " + str(exc))
                    messagebox.showinfo(self._tr('tk_130', '처리 결과'), self.status.get())
                else:
                    self.progress.stop()
                    self.set_busy(False)
                    self.scan_status_badge.set(self._tr('tk_131', '❌ 작업 오류'))
                    self.badge_lbl.configure(foreground="#dc3545")
                    self.scan_phase_str.set(self._tr('tk_132', '오류로 인해 중단됨'))
                    self.status.set("작업 실패: " + payload)
                    self.note("[오류] " + payload)
                    messagebox.showerror(self._tr('tk_133', '작업 실패'), payload)
        except queue.Empty:
            pass
        try:
            self.window.after(100, self.poll)
        except Exception:
            pass

    def close(self):
        if self.busy:
            messagebox.showinfo(self._tr('tk_134', '작업 진행 중'), self._tr('tk_135', '검색은 취소 버튼으로 중단할 수 있습니다. 작업이 끝난 뒤 닫아 주세요.'))
            return
        self.window.destroy()


def main():
    import sys
    if sys.platform != "win32" or sys.getwindowsversion().major < 10:
        raise SystemExit("JY File Cleaner는 Windows 10 이상 전용입니다.")
    window = tk.Tk()
    CleanerApp(window)
    window.mainloop()
