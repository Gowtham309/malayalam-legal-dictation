"""Shared fakes and fixtures for MS Word bridge, focus guard, and formatting tests."""

from __future__ import annotations

from dataclasses import dataclass, field

import pytest

from src.domain.enums import Alignment, ScriptKind
from src.domain.errors import WordDialogError, WordFocusError
from src.domain.models import FormattingState, LayoutPreset
from src.word.com_bridge import WordComBridge
from src.word.com_client import WordWindowSnapshot
from src.word.focus_guard import Win32FocusGuard
from src.word.formatting import apply_forward_formatting, apply_page_margins, apply_range_formatting


@dataclass
class FakeFont:
    """In-memory stand-in for Word COM Range.Font."""

    Name: str = "Times New Roman"
    Size: float = 12.0
    Bold: bool = False
    Italic: bool = False
    Underline: int = 0
    NameBi: str = "Noto Sans Malayalam"
    SizeBi: float = 12.0
    BoldBi: bool = False
    ItalicBi: bool = False


@dataclass
class FakeParagraphFormat:
    """In-memory stand-in for Word COM ParagraphFormat."""

    Alignment: int = 0
    LineSpacingRule: int = 0
    LineSpacing: float = 12.0


@dataclass
class FakePageSetup:
    """In-memory stand-in for Word COM PageSetup."""

    LeftMargin: float = 72.0
    RightMargin: float = 72.0
    TopMargin: float = 72.0
    BottomMargin: float = 72.0


@dataclass
class FakeRangeRecord:
    """Recorded formatting/text span applied inside FakeWordComClient."""

    start: int
    end: int
    text: str
    script: ScriptKind
    Font: FakeFont = field(default_factory=FakeFont)
    ParagraphFormat: FakeParagraphFormat = field(default_factory=FakeParagraphFormat)


@dataclass
class FakeWin32Backend:
    """Controllable Win32Backend fake for deterministic focus and modal tests."""

    valid_hwnds: set[int] = field(default_factory=lambda: {1001})
    disabled_hwnds: set[int] = field(default_factory=set)
    fg_hwnd: int = 1001
    hwnd_pids: dict[int, int] = field(default_factory=lambda: {1001: 4242, 2002: 7777})
    hwnd_classes: dict[int, str] = field(
        default_factory=lambda: {1001: "OpusApp", 2002: "Chrome_WidgetWin_1"}
    )
    modal_pids: set[int] = field(default_factory=set)
    modal_thread_hwnds: set[int] = field(default_factory=set)

    def is_window(self, hwnd: int) -> bool:
        return hwnd in self.valid_hwnds

    def is_window_enabled(self, hwnd: int) -> bool:
        return hwnd not in self.disabled_hwnds

    def get_foreground_window(self) -> int:
        return self.fg_hwnd

    def get_window_pid(self, hwnd: int) -> int:
        return self.hwnd_pids.get(hwnd, 0)

    def get_window_class(self, hwnd: int) -> str:
        return self.hwnd_classes.get(hwnd, "")

    def has_modal_dialog(self, pid: int) -> bool:
        return pid in self.modal_pids

    def is_thread_in_modal(self, hwnd: int) -> bool:
        return hwnd in self.modal_thread_hwnds


class FakeWordComClient:
    """In-memory WordComClient fake modeling document buffer, styles, and COM errors."""

    def __init__(
        self,
        *,
        hwnd: int = 1001,
        doc_id: str = "Draft.docx::1001",
        initial_text: str = "",
        initial_paragraphs: list[tuple[int, int, FakeFont, FakeParagraphFormat]] | None = None,
    ) -> None:
        self.hwnd = hwnd
        self.doc_id = doc_id
        self.buffer = initial_text
        self.sel_start = len(initial_text)
        self.sel_end = len(initial_text)
        self.is_read_only = False
        self.is_protected_view = False
        self.doc_open = True
        self.snapshot_error: Exception | None = None
        self.read_error: Exception | None = None
        self.page_setup = FakePageSetup()
        self.inserted_runs: list[FakeRangeRecord] = []
        self.existing_paragraphs = list(initial_paragraphs or [])
        self.forward_ranges: list[FakeRangeRecord] = []
        self.heading_calls: list[tuple[FormattingState, float, bool]] = []
        self.body_calls: list[tuple[FormattingState, float]] = []
        self.delete_calls: list[tuple[int, int]] = []
        self.applied_presets: list[tuple[LayoutPreset, FormattingState]] = []
        self.line_spacing = 1.5

    def get_snapshot(self) -> WordWindowSnapshot | None:
        if self.snapshot_error is not None:
            raise self.snapshot_error
        if not self.doc_open:
            return None
        return WordWindowSnapshot(
            hwnd=self.hwnd,
            doc_id=self.doc_id,
            is_read_only=self.is_read_only,
            is_protected_view=self.is_protected_view,
            sel_start=self.sel_start,
            sel_end=self.sel_end,
            doc_end=len(self.buffer),
        )

    def read_range_text(self, start: int, end: int) -> str:
        if self.read_error is not None:
            raise self.read_error
        return self.buffer[start:end]

    def insert_text_run(
        self, text: str, script: ScriptKind, fmt: FormattingState, line_spacing: float
    ) -> tuple[int, int]:
        if not self.doc_open:
            raise WordFocusError("No open Microsoft Word document found.")
        start = self.sel_start
        self.buffer = self.buffer[:start] + text + self.buffer[self.sel_end :]
        end = start + len(text)
        record = FakeRangeRecord(start=start, end=end, text=text, script=script)
        apply_range_formatting(record, script, fmt, line_spacing)
        self.inserted_runs.append(record)
        self.sel_start = end
        self.sel_end = end
        return start, end

    def delete_range(self, start: int, end: int) -> None:
        self.delete_calls.append((start, end))
        self.buffer = self.buffer[:start] + self.buffer[end:]
        self.sel_start = start
        self.sel_end = start

    def apply_preset_to_selection(self, preset: LayoutPreset, fmt: FormattingState) -> None:
        if not self.doc_open:
            raise WordFocusError("No open Microsoft Word document found.")
        apply_page_margins(self.page_setup, preset)
        tail = FakeRangeRecord(
            start=self.sel_start,
            end=len(self.buffer),
            text=self.buffer[self.sel_start :],
            script=ScriptKind.MALAYALAM,
        )
        apply_forward_formatting(tail, fmt, preset.line_spacing)
        self.forward_ranges.append(tail)
        self.applied_presets.append((preset, fmt))
        self.line_spacing = preset.line_spacing

    def is_current_paragraph_empty(self) -> bool:
        para_start = self.buffer.rfind("\r", 0, self.sel_start)
        start_idx = 0 if para_start < 0 else para_start + 1
        para_end = self.buffer.find("\r", self.sel_end)
        end_idx = len(self.buffer) if para_end < 0 else para_end
        return self.buffer[start_idx:end_idx] == ""

    def apply_heading_paragraph(
        self, fmt: FormattingState, line_spacing: float, *, numbered: bool
    ) -> None:
        self.heading_calls.append((fmt, line_spacing, numbered))
        rec = FakeRangeRecord(self.sel_start, self.sel_end, "", ScriptKind.MALAYALAM)
        apply_forward_formatting(rec, fmt, line_spacing)
        self.forward_ranges.append(rec)

    def apply_body_paragraph(self, fmt: FormattingState, line_spacing: float) -> None:
        self.body_calls.append((fmt, line_spacing))
        rec = FakeRangeRecord(self.sel_start, self.sel_end, "", ScriptKind.MALAYALAM)
        apply_forward_formatting(rec, fmt, line_spacing)
        self.forward_ranges.append(rec)

    def simulate_manual_edit(self, pos: int, replacement: str, span_len: int = 0) -> None:
        self.buffer = self.buffer[:pos] + replacement + self.buffer[pos + span_len :]

    def simulate_modal_rpc_error(self) -> None:
        self.snapshot_error = WordDialogError("Word modal open")

    def simulate_com_unavailable(self) -> None:
        self.snapshot_error = WordFocusError("Word unavailable")


def make_cause_title_paragraph() -> tuple[int, int, FakeFont, FakeParagraphFormat]:
    """Create an untouched 16pt centered bold court cause-title paragraph for S-07."""
    font = FakeFont(
        Name="Times New Roman",
        Size=16.0,
        Bold=True,
        NameBi="Noto Sans Malayalam",
        SizeBi=16.0,
        BoldBi=True,
    )
    para = FakeParagraphFormat(Alignment=1, LineSpacingRule=5, LineSpacing=18.0)
    return (0, 42, font, para)


@pytest.fixture
def fake_win32_backend() -> FakeWin32Backend:
    return FakeWin32Backend()


@pytest.fixture
def fake_word_com() -> FakeWordComClient:
    return FakeWordComClient()


@pytest.fixture
def focus_guard(fake_win32_backend: FakeWin32Backend) -> Win32FocusGuard:
    return Win32FocusGuard(backend=fake_win32_backend)


@pytest.fixture
def word_bridge(focus_guard: Win32FocusGuard, fake_word_com: FakeWordComClient) -> WordComBridge:
    return WordComBridge(
        guard=focus_guard,
        installed_ml_fonts={"Noto Sans Malayalam", "Nirmala UI", "Rachana"},
        installed_en_fonts={"Times New Roman", "Calibri"},
        com_client=fake_word_com,
    )


def default_petition_preset() -> LayoutPreset:
    """Return Legal Petition preset matching S-07 specifications."""
    return LayoutPreset(
        id="builtin-legal-petition",
        name="Legal Petition",
        is_builtin=True,
        formatting=FormattingState(
            malayalam_font="Rachana",
            english_font="Times New Roman",
            font_size_pt=13.0,
            alignment=Alignment.JUSTIFY,
        ),
        margin_left_in=1.5,
        margin_right_in=1.0,
        margin_top_in=1.0,
        margin_bottom_in=1.0,
        line_spacing=1.5,
        heading_numbering_enabled=True,
    )
