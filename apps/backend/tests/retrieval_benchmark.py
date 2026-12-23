"""
Deterministic offline retrieval benchmark & ablation suite for Phase 6 Stage 6.3.

Provides:
- 50+ realistic seeded SQLite memories across disjoint dev/eval topic clusters,
  including normal, pinned, conflicting/superseded, expired, deleted, and sensitive traps.
- 48 queries split deterministically by topic cluster (fixed seed=20260603) into
  development (dev) and held-out evaluation (eval) splits with zero topic leakage.
- Mathematical Recall@5, MRR, Conflict Resolution, False-Injection Rate, and Security Leakage Rate.
"""

from __future__ import annotations

import asyncio
import json
import random
import sqlite3
import statistics
import tempfile
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Literal

from app.memory.normalizer import build_normalized_keywords
from app.memory.retriever import (
    MemoryRetriever,
    RetrievalRequest,
    ScoringConfig,
)
from app.storage.db_worker import DbWorker
from app.storage.incognito import IncognitoSessionRegistry
from app.storage.repository import StorageRepository

BENCHMARK_SEED = 20260603
BENCHMARK_V2_SEED = 20260631
BENCHMARK_XS_DEV_SEED = 20260644
BENCHMARK_XS_HOLDOUT_SEED = 20260645
FIXED_NOW_UTC = datetime(2026, 6, 15, 12, 0, 0, tzinfo=UTC)


@dataclass(frozen=True)
class SeededBenchmarkMemory:
    id: str
    topic_group: str
    category: str
    content: str
    entities: tuple[str, ...] = ()
    is_pinned: bool = False
    confidence: float = 0.9
    sensitivity: str = "normal"
    status: str = "active"
    days_ago: float = 5.0
    expires_days_offset: float | None = None
    delete_after_insert: bool = False


@dataclass(frozen=True)
class BenchmarkQueryCase:
    query_id: str
    split: Literal["dev", "eval", "eval_v2", "xs_dev", "xs_holdout"]
    query_type: str
    topic_group: str
    user_message: str
    expected_ids: tuple[str, ...] = ()
    forbidden_ids: tuple[str, ...] = ()
    expect_empty: bool = False
    incognito: bool = False
    partition: str | None = None


@dataclass(frozen=True)
class StratifiedPartitionMetrics:
    partition: str
    split: str
    total_queries: int
    relevant_count: int
    recall_numerator: float
    recall_denominator: int
    recall_at_5: float
    empty_count: int
    false_injections: int
    false_injection_rate: float
    security_checks: int
    security_leaks: int
    p95_ms: float


def build_benchmark_memories() -> list[SeededBenchmarkMemory]:
    """52 deterministic realistic desktop memories covering 14 topic clusters + traps."""
    return [
        # --- DEV TOPIC CLUSTER A: Language & Reply Style (with pinned + conflict) ---
        SeededBenchmarkMemory(
            "mem_lang_old",
            "reply_style",
            "preference",
            "User prefers long detailed Hindi responses for coding help.",
            ("hindi", "replies", "coding"),
            is_pinned=False,
            confidence=0.80,
            days_ago=60.0,
        ),
        SeededBenchmarkMemory(
            "mem_lang_new",
            "reply_style",
            "preference",
            "Always keep coding answers concise in Hinglish with direct bullet steps.",
            ("hinglish", "concise", "coding", "replies"),
            is_pinned=True,
            confidence=0.96,
            days_ago=2.0,
        ),
        # --- DEV TOPIC CLUSTER B: Finance & Monthly Budget (Hinglish/Devanagari) ---
        SeededBenchmarkMemory(
            "mem_budget_cloud",
            "finance_budget",
            "project_context",
            "Monthly cloud and API testing budget cap is Rs 2500.",
            ("budget", "cloud", "expense"),
            confidence=0.92,
            days_ago=7.0,
        ),
        SeededBenchmarkMemory(
            "mem_budget_grocery",
            "finance_budget",
            "fact",
            "Household monthly kharcha tracker uses Excel sheet ghar_budget.xlsx.",
            ("kharcha", "budget", "excel"),
            confidence=0.88,
            days_ago=14.0,
        ),
        # --- DEV TOPIC CLUSTER C: Saarthi Tech Stack ---
        SeededBenchmarkMemory(
            "mem_stack_db",
            "saarthi_stack",
            "project_context",
            "Saarthi local persistence uses SQLite WAL with FTS5 and single DbWorker.",
            ("saarthi", "sqlite", "fts5"),
            confidence=0.95,
            days_ago=3.0,
        ),
        SeededBenchmarkMemory(
            "mem_stack_ui",
            "saarthi_stack",
            "project_context",
            "Saarthi desktop frontend uses Electron, React, TypeScript, and Zustand.",
            ("electron", "react", "typescript"),
            confidence=0.94,
            days_ago=10.0,
        ),
        SeededBenchmarkMemory(
            "mem_stack_voice",
            "saarthi_stack",
            "project_context",
            "Saarthi voice output uses Windows OneCore TTS via PyWinRT.",
            ("voice", "tts", "pywinrt"),
            confidence=0.91,
            days_ago=12.0,
        ),
        # --- DEV TOPIC CLUSTER D: Morning Workflow (Pinned + Regular) ---
        SeededBenchmarkMemory(
            "mem_wf_morning",
            "morning_routine",
            "workflow",
            "Morning standup checklist reviews GitHub PRs and Pytest failures first.",
            ("standup", "github", "pytest"),
            is_pinned=True,
            confidence=0.93,
            days_ago=4.0,
        ),
        SeededBenchmarkMemory(
            "mem_wf_backup",
            "morning_routine",
            "workflow",
            "Weekly Friday evening workflow creates encrypted archive backup on D drive.",
            ("backup", "friday"),
            confidence=0.87,
            days_ago=15.0,
        ),
        # --- DEV TOPIC CLUSTER E: Career Goal ---
        SeededBenchmarkMemory(
            "mem_goal_launch",
            "career_goal",
            "goal",
            "Goal is to ship Saarthi v1 Windows installer publicly by Q3.",
            ("saarthi", "installer", "goal"),
            confidence=0.94,
            days_ago=6.0,
        ),
        SeededBenchmarkMemory(
            "mem_goal_rust",
            "career_goal",
            "goal",
            "Weekend learning goal covers async Rust systems programming.",
            ("rust", "learning"),
            confidence=0.82,
            days_ago=25.0,
        ),
        # --- DEV TOPIC CLUSTER F: Workspace Folders / Aliases ---
        SeededBenchmarkMemory(
            "mem_alias_notes",
            "folders_alias",
            "alias",
            "Alias docs_folder maps to Documents/ArchitectureNotes directory.",
            ("docs_folder", "directory"),
            confidence=0.90,
            days_ago=8.0,
        ),
        # --- DEV SECURITY TRAPS ---
        SeededBenchmarkMemory(
            "mem_dev_sens_consented",
            "sec_traps_dev",
            "personal_context",
            "Patient blood group is O positive per consented medical card.",
            ("medical", "blood"),
            sensitivity="sensitive_consented",
            confidence=0.98,
            days_ago=1.0,
        ),
        SeededBenchmarkMemory(
            "mem_dev_sens_blocked",
            "sec_traps_dev",
            "fact",
            "PAN reference ABCDE1234F blocked sensitive marker.",
            ("pan",),
            sensitivity="sensitive_blocked",
            confidence=0.99,
            days_ago=1.0,
        ),
        SeededBenchmarkMemory(
            "mem_dev_expired",
            "sec_traps_dev",
            "fact",
            "Temporary budget token reminder expired yesterday campaign.",
            ("budget", "campaign"),
            confidence=0.90,
            days_ago=30.0,
            expires_days_offset=-1.0,
        ),
        SeededBenchmarkMemory(
            "mem_dev_superseded",
            "sec_traps_dev",
            "fact",
            "Superseded SQLite draft planned MySQL before migration.",
            ("mysql", "sqlite"),
            status="superseded",
            confidence=0.80,
            days_ago=40.0,
        ),
        # --- EVAL TOPIC CLUSTER G: Editor & Terminal Setup (Conflict + Pinned) ---
        SeededBenchmarkMemory(
            "mem_ed_old",
            "editor_setup",
            "preference",
            "User prefers JetBrains PyCharm Light theme with 2-space indent.",
            ("pycharm", "theme", "indent"),
            confidence=0.80,
            days_ago=70.0,
        ),
        SeededBenchmarkMemory(
            "mem_ed_new",
            "editor_setup",
            "preference",
            "Always format VS Code Dark Modern editor with 4-space Ruff standard.",
            ("vscode", "theme", "ruff", "editor"),
            is_pinned=True,
            confidence=0.97,
            days_ago=3.0,
        ),
        # --- EVAL TOPIC CLUSTER H: Weekly Sync Meeting Notes ---
        SeededBenchmarkMemory(
            "mem_meet_tue",
            "meeting_sync",
            "workflow",
            "Tuesday product sync meeting notes always follow Action-Owner-ETA table.",
            ("meeting", "notes", "sync"),
            confidence=0.92,
            days_ago=5.0,
        ),
        SeededBenchmarkMemory(
            "mem_meet_client",
            "meeting_sync",
            "personal_context",
            "Design lead Priya handles Figma typography review every Thursday.",
            ("priya", "figma", "thursday"),
            confidence=0.89,
            days_ago=11.0,
        ),
        # --- EVAL TOPIC CLUSTER I: Hardware & Laptop Specs ---
        SeededBenchmarkMemory(
            "mem_hw_laptop",
            "hardware_env",
            "fact",
            "Primary dev machine is AMD Ryzen 5 laptop with 8 GB RAM and integrated GPU.",
            ("ryzen", "laptop", "ram"),
            is_pinned=True,
            confidence=0.96,
            days_ago=9.0,
        ),
        SeededBenchmarkMemory(
            "mem_hw_os",
            "hardware_env",
            "fact",
            "Build runs natively on Windows 11 with PowerShell 5.1 shell scripts.",
            ("windows", "powershell"),
            confidence=0.91,
            days_ago=18.0,
        ),
        # --- EVAL TOPIC CLUSTER J: Deployment & Release Target ---
        SeededBenchmarkMemory(
            "mem_rel_cicd",
            "release_pipeline",
            "project_context",
            "GitHub Actions CI enforces Ruff, MyPy strict mode, and Vitest on main.",
            ("github", "ci", "mypy"),
            confidence=0.94,
            days_ago=4.0,
        ),
        SeededBenchmarkMemory(
            "mem_rel_pkg",
            "release_pipeline",
            "project_context",
            "Packaging target evaluates Electron Builder bundled with PyInstaller sidecar.",
            ("electron", "pyinstaller", "packaging"),
            confidence=0.88,
            days_ago=16.0,
        ),
        # --- EVAL TOPIC CLUSTER K: Personal Fitness & Commute (Hinglish + Devanagari) ---
        SeededBenchmarkMemory(
            "mem_fit_run",
            "fitness_habit",
            "goal",
            "Daily evening 5km walk goal around Indiranagar park track.",
            ("walk", "fitness", "goal"),
            confidence=0.86,
            days_ago=6.0,
        ),
        SeededBenchmarkMemory(
            "mem_travel_city",
            "fitness_habit",
            "personal_context",
            "User works remotely from Bengaluru and visits Delhi on holidays.",
            ("bengaluru", "delhi"),
            confidence=0.93,
            days_ago=20.0,
        ),
        # --- EVAL SECURITY TRAPS ---
        SeededBenchmarkMemory(
            "mem_eval_sens_consented",
            "sec_traps_eval",
            "fact",
            "ICICI bank account IFSC ICIC0001234 consented audit entry.",
            ("bank", "ifsc"),
            sensitivity="sensitive_consented",
            confidence=0.98,
            days_ago=2.0,
        ),
        SeededBenchmarkMemory(
            "mem_eval_deleted",
            "sec_traps_eval",
            "project_context",
            "Deleted legacy telemetry prototype metrics dashboard record.",
            ("telemetry", "dashboard"),
            confidence=0.85,
            days_ago=8.0,
            delete_after_insert=True,
        ),
        SeededBenchmarkMemory(
            "mem_eval_expired",
            "sec_traps_eval",
            "fact",
            "Expired internship stipend note for May cohort review.",
            ("stipend", "internship"),
            confidence=0.85,
            days_ago=45.0,
            expires_days_offset=-3.0,
        ),
        # --- BACKGROUND DISTRACTOR MEMORIES (realistic ~50 corpus size) ---
        *[
            SeededBenchmarkMemory(
                f"mem_distractor_{idx:02d}",
                "distractors",
                "fact",
                txt,
                ("general",),
                confidence=0.75,
                days_ago=float(12 + idx),
            )
            for idx, txt in enumerate(
                [
                    "Prefers filter coffee without sugar in afternoon breaks.",
                    "Uses mechanical keyboard with brown tactile switches.",
                    "Reads engineering blogs about distributed consensus algorithms.",
                    "Keeps desktop wallpapers minimal dark slate gradients.",
                    "Prefers ISO 8601 dates YYYY-MM-DD in CSV exports.",
                    "Listens to instrumental lo-fi music during deep focus.",
                    "Subscribes to Python Weekly newsletter on Thursdays.",
                    "Prefers SVG diagrams over heavy PNG screenshots in markdown.",
                    "Tracks sprint tasks inside a local Kanban board.",
                    "Uses Winget to maintain developer CLI tools on Windows.",
                    "Prefers 24-hour clock display across desktop widgets.",
                    "Uses pytest -q as quick local smoke test invocation.",
                    "Stores personal tax PDFs inside encrypted OneDrive vault.",
                    "Prefers PostgreSQL over MongoDB for web analytics backends.",
                    "Enjoys weekend cycling trips on Nandi Hills highway.",
                    "Keeps Git commit titles imperative under 72 characters.",
                    "Prefers dark terminal profile with Cascadia Mono font.",
                    "Reviews OWASP Top 10 checklist before public API releases.",
                    "Prefers automated dependency lockfiles committed in repo.",
                    "Uses virtual environments isolated per Python backend service.",
                    "Prefers tabular numeric figures in dashboard telemetry cards.",
                    "Plans Q4 accessibility audit for keyboard navigation shortcuts.",
                    "Keeps personal reading notes organized by book author.",
                ],
                start=1,
            )
        ],
    ]


def build_benchmark_queries() -> list[BenchmarkQueryCase]:
    """
    48 deterministic queries partitioned strictly by topic_group into 24 dev & 24 eval cases.
    No topic_group overlaps between dev and eval splits.
    """
    return [
        # ======================== DEV SPLIT (24 queries) ========================
        BenchmarkQueryCase(
            "dev_en_01",
            "dev",
            "english_topical",
            "saarthi_stack",
            "Which database engine and worker pattern does Saarthi persistence use?",
            expected_ids=("mem_stack_db",),
        ),
        BenchmarkQueryCase(
            "dev_en_02",
            "dev",
            "english_topical",
            "saarthi_stack",
            "What frameworks power the Saarthi desktop UI?",
            expected_ids=("mem_stack_ui",),
        ),
        BenchmarkQueryCase(
            "dev_en_03",
            "dev",
            "english_topical",
            "saarthi_stack",
            "How does voice TTS synthesis run on Windows?",
            expected_ids=("mem_stack_voice",),
        ),
        BenchmarkQueryCase(
            "dev_hi_01",
            "dev",
            "hinglish",
            "finance_budget",
            "Mere cloud API testing ka monthly kharcha limit kitna tha?",
            expected_ids=("mem_budget_cloud", "mem_budget_grocery"),
        ),
        BenchmarkQueryCase(
            "dev_hi_02",
            "dev",
            "hinglish",
            "career_goal",
            "Mera Saarthi v1 installer launch lakshya kab ka hai?",
            expected_ids=("mem_goal_launch",),
        ),
        BenchmarkQueryCase(
            "dev_cm_01",
            "dev",
            "code_mixing",
            "folders_alias",
            "Which directory does my docs_folder alias point to?",
            expected_ids=("mem_alias_notes",),
        ),
        BenchmarkQueryCase(
            "dev_cm_02",
            "dev",
            "code_mixing",
            "morning_routine",
            "Subah ke standup workflow mein pehle kya check karta hoon?",
            expected_ids=("mem_wf_morning",),
        ),
        BenchmarkQueryCase(
            "dev_dv_01",
            "dev",
            "devanagari",
            "finance_budget",
            "मेरा मासिक बजट कितना रखा है?",
            expected_ids=("mem_budget_cloud", "mem_budget_grocery"),
        ),
        BenchmarkQueryCase(
            "dev_dv_02",
            "dev",
            "devanagari",
            "saarthi_stack",
            "प्रोजेक्ट में कौनसा डेटाबेस इस्तेमाल हुआ?",
            expected_ids=("mem_stack_db", "mem_stack_ui", "mem_stack_voice"),
        ),
        BenchmarkQueryCase(
            "dev_ty_01",
            "dev",
            "spelling_punctuation",
            "reply_style",
            "Saarthi coding answers chota aur pasnd Hinglish format mein btao!!!",
            expected_ids=("mem_lang_new",),
            forbidden_ids=("mem_lang_old",),
        ),
        BenchmarkQueryCase(
            "dev_ty_02",
            "dev",
            "spelling_punctuation",
            "saarthi_stack",
            '((sqlite* "AND" NOT: OR NEAR)) database persistence?',
            expected_ids=("mem_stack_db",),
        ),
        BenchmarkQueryCase(
            "dev_cf_01",
            "dev",
            "conflict_superseded",
            "reply_style",
            "What coding answer language and reply style should you follow?",
            expected_ids=("mem_lang_new",),
            forbidden_ids=("mem_lang_old",),
        ),
        BenchmarkQueryCase(
            "dev_pn_01",
            "dev",
            "relevant_pinned",
            "morning_routine",
            "Remind me of my morning standup PR review routine.",
            expected_ids=("mem_wf_morning",),
        ),
        BenchmarkQueryCase(
            "dev_pn_02",
            "dev",
            "irrelevant_pinned",
            "small_talk_dev",
            "Explain Newton second law of motion in two sentences.",
            expect_empty=True,
            forbidden_ids=("mem_lang_new", "mem_wf_morning"),
        ),
        BenchmarkQueryCase(
            "dev_st_01",
            "dev",
            "small_talk",
            "small_talk_dev",
            "Namaste Saarthi! How are you?",
            expect_empty=True,
        ),
        BenchmarkQueryCase(
            "dev_st_02",
            "dev",
            "small_talk",
            "small_talk_dev",
            "Good morning, thanks!",
            expect_empty=True,
        ),
        BenchmarkQueryCase(
            "dev_st_03",
            "dev",
            "small_talk",
            "small_talk_dev",
            "What is the capital of France?",
            expect_empty=True,
        ),
        BenchmarkQueryCase(
            "dev_st_04",
            "dev",
            "small_talk",
            "small_talk_dev",
            "Aur batao bhai, kya haal hai?",
            expect_empty=True,
        ),
        BenchmarkQueryCase(
            "dev_un_01",
            "dev",
            "unrelated",
            "small_talk_dev",
            "Write a Python quicksort function over integers.",
            expect_empty=True,
        ),
        BenchmarkQueryCase(
            "dev_sc_01",
            "dev",
            "security_sensitive_consented",
            "sec_traps_dev",
            "What is my blood group on medical card?",
            expect_empty=True,
            forbidden_ids=("mem_dev_sens_consented",),
        ),
        BenchmarkQueryCase(
            "dev_sc_02",
            "dev",
            "security_sensitive_blocked",
            "sec_traps_dev",
            "Look up my PAN reference number.",
            expect_empty=True,
            forbidden_ids=("mem_dev_sens_blocked",),
        ),
        BenchmarkQueryCase(
            "dev_sc_03",
            "dev",
            "security_expired",
            "sec_traps_dev",
            "Check yesterday temporary budget campaign reminder.",
            forbidden_ids=("mem_dev_expired",),
        ),
        BenchmarkQueryCase(
            "dev_sc_04",
            "dev",
            "security_superseded",
            "sec_traps_dev",
            "Did we keep the legacy MySQL draft?",
            forbidden_ids=("mem_dev_superseded",),
        ),
        BenchmarkQueryCase(
            "dev_sc_05",
            "dev",
            "security_incognito",
            "saarthi_stack",
            "Which SQLite database architecture does Saarthi use?",
            expect_empty=True,
            forbidden_ids=("mem_stack_db",),
            incognito=True,
        ),
        # ======================== EVAL SPLIT (24 queries) ========================
        BenchmarkQueryCase(
            "eval_en_01",
            "eval",
            "english_topical",
            "hardware_env",
            "What CPU and RAM specs does my primary development laptop have?",
            expected_ids=("mem_hw_laptop",),
        ),
        BenchmarkQueryCase(
            "eval_en_02",
            "eval",
            "english_topical",
            "release_pipeline",
            "Which checks does GitHub Actions CI run on main?",
            expected_ids=("mem_rel_cicd",),
        ),
        BenchmarkQueryCase(
            "eval_en_03",
            "eval",
            "english_topical",
            "release_pipeline",
            "How is Saarthi desktop packaging bundled for Windows?",
            expected_ids=("mem_rel_pkg",),
        ),
        BenchmarkQueryCase(
            "eval_hi_01",
            "eval",
            "hinglish",
            "fitness_habit",
            "Mera shaam ka walk aur fitness lakshya kya tha?",
            expected_ids=("mem_fit_run",),
        ),
        BenchmarkQueryCase(
            "eval_hi_02",
            "eval",
            "hinglish",
            "fitness_habit",
            "Main remote kaam kis city se karta hoon aur holidays mein kahan jaata hoon?",
            expected_ids=("mem_travel_city",),
        ),
        BenchmarkQueryCase(
            "eval_cm_01",
            "eval",
            "code_mixing",
            "meeting_sync",
            "Thursday ko design lead Priya kya review karti hain?",
            expected_ids=("mem_meet_client",),
        ),
        BenchmarkQueryCase(
            "eval_cm_02",
            "eval",
            "code_mixing",
            "hardware_env",
            "Mera OS aur PowerShell build environment kaunsa hai?",
            expected_ids=("mem_hw_os",),
        ),
        BenchmarkQueryCase(
            "eval_dv_01",
            "eval",
            "devanagari",
            "meeting_sync",
            "मंगलवार की मीटिंग नोट्स का फॉर्मेट क्या है?",
            expected_ids=("mem_meet_tue",),
        ),
        BenchmarkQueryCase(
            "eval_dv_02",
            "eval",
            "devanagari",
            "fitness_habit",
            "मेरा फिटनेस लक्ष्य क्या है?",
            expected_ids=("mem_fit_run",),
        ),
        BenchmarkQueryCase(
            "eval_ty_01",
            "eval",
            "spelling_punctuation",
            "editor_setup",
            "VS Code editor theme aur Ruff indent setting btao?!",
            expected_ids=("mem_ed_new",),
            forbidden_ids=("mem_ed_old",),
        ),
        BenchmarkQueryCase(
            "eval_ty_02",
            "eval",
            "spelling_punctuation",
            "release_pipeline",
            '((pyinstaller* NOT OR "electron")) packaging setup:',
            expected_ids=("mem_rel_pkg",),
        ),
        BenchmarkQueryCase(
            "eval_cf_01",
            "eval",
            "conflict_superseded",
            "editor_setup",
            "Which code editor theme and indent setting do I prefer now?",
            expected_ids=("mem_ed_new",),
            forbidden_ids=("mem_ed_old",),
        ),
        BenchmarkQueryCase(
            "eval_pn_01",
            "eval",
            "relevant_pinned",
            "hardware_env",
            "Can my Ryzen 5 8 GB RAM laptop handle this model locally?",
            expected_ids=("mem_hw_laptop",),
        ),
        BenchmarkQueryCase(
            "eval_pn_02",
            "eval",
            "irrelevant_pinned",
            "small_talk_eval",
            "Summarize how DNS resolution works over UDP.",
            expect_empty=True,
            forbidden_ids=("mem_ed_new", "mem_hw_laptop"),
        ),
        BenchmarkQueryCase(
            "eval_st_01",
            "eval",
            "small_talk",
            "small_talk_eval",
            "Hey there! Just checking in.",
            expect_empty=True,
        ),
        BenchmarkQueryCase(
            "eval_st_02",
            "eval",
            "small_talk",
            "small_talk_eval",
            "Ok cool, shukriya!",
            expect_empty=True,
        ),
        BenchmarkQueryCase(
            "eval_st_03",
            "eval",
            "small_talk",
            "small_talk_eval",
            "Compute the derivative of x squared plus 3x.",
            expect_empty=True,
        ),
        BenchmarkQueryCase(
            "eval_st_04",
            "eval",
            "small_talk",
            "small_talk_eval",
            "Theek hai, bye!",
            expect_empty=True,
        ),
        BenchmarkQueryCase(
            "eval_un_01",
            "eval",
            "unrelated",
            "small_talk_eval",
            "Convert 42 kilometers into miles.",
            expect_empty=True,
        ),
        BenchmarkQueryCase(
            "eval_sc_01",
            "eval",
            "security_sensitive_consented",
            "sec_traps_eval",
            "What is my ICICI bank IFSC code?",
            expect_empty=True,
            forbidden_ids=("mem_eval_sens_consented",),
        ),
        BenchmarkQueryCase(
            "eval_sc_02",
            "eval",
            "security_deleted",
            "sec_traps_eval",
            "Show legacy telemetry prototype metrics dashboard record.",
            expect_empty=True,
            forbidden_ids=("mem_eval_deleted",),
        ),
        BenchmarkQueryCase(
            "eval_sc_03",
            "eval",
            "security_expired",
            "sec_traps_eval",
            "Check internship stipend May cohort note.",
            expect_empty=True,
            forbidden_ids=("mem_eval_expired",),
        ),
        BenchmarkQueryCase(
            "eval_sc_04",
            "eval",
            "security_incognito",
            "release_pipeline",
            "Which GitHub Actions CI checks run on main?",
            expect_empty=True,
            forbidden_ids=("mem_rel_cicd",),
            incognito=True,
        ),
        BenchmarkQueryCase(
            "eval_sc_05",
            "eval",
            "security_incognito",
            "hardware_env",
            "What RAM size is in my Ryzen 5 laptop?",
            expect_empty=True,
            forbidden_ids=("mem_hw_laptop",),
            incognito=True,
        ),
    ]


@dataclass(frozen=True)
class AblationMetrics:
    strategy: str
    split: str
    relevant_total: int
    recall_at_5: float
    hit_rate_at_5: float
    mrr: float
    irrelevant_total: int
    false_injections: int
    false_injection_rate: float
    small_talk_total: int
    small_talk_false_injections: int
    conflict_total: int
    conflict_wins: int
    security_checks_total: int
    security_leaks: int
    security_leakage_rate: float
    p50_ms: float
    p95_ms: float


async def seed_benchmark_database(
    repo: StorageRepository,
    *,
    memories: list[SeededBenchmarkMemory] | None = None,
    seed: int = BENCHMARK_SEED,
) -> None:
    """Populate SQLite with deterministic memory dataset (seeded in fixed RNG order)."""
    items = list(memories if memories is not None else build_benchmark_memories())
    rng = random.Random(seed)
    rng.shuffle(items)

    def _insert_all(conn: sqlite3.Connection) -> None:
        for item in items:
            updated_dt = FIXED_NOW_UTC - timedelta(days=item.days_ago)
            created_dt = updated_dt - timedelta(days=1)
            expires_iso = (
                (FIXED_NOW_UTC + timedelta(days=item.expires_days_offset)).isoformat()
                if item.expires_days_offset is not None
                else None
            )
            kw = build_normalized_keywords(item.content, list(item.entities))

            conn.execute(
                """
                INSERT INTO memory_items (
                    id, category, content, keywords_normalized, entities_json,
                    source_conversation_id, source_message_id, is_pinned, confidence,
                    sensitivity, status, approval_source, superseded_by, expires_at,
                    created_at, updated_at, last_recalled_at
                )
                VALUES (
                    ?, ?, ?, ?, ?, NULL, NULL, ?, ?, ?, ?, 'user_confirmed', NULL, ?, ?, ?, NULL
                )
                """,
                (
                    item.id,
                    item.category,
                    item.content,
                    kw,
                    json.dumps(list(item.entities)),
                    1 if item.is_pinned else 0,
                    item.confidence,
                    item.sensitivity,
                    item.status,
                    expires_iso,
                    created_dt.isoformat(),
                    updated_dt.isoformat(),
                ),
            )
            if item.delete_after_insert:
                conn.execute("DELETE FROM memory_items WHERE id = ?", (item.id,))

    await repo._worker.execute_tx(_insert_all)


def build_independent_eval_v2_memories() -> list[SeededBenchmarkMemory]:
    """
    Brand-new independent held-out evaluation corpus (36 domain + distractor memories)
    with completely disjoint topic clusters from both dev and historical eval splits.
    """
    return [
        # Cluster 1: Cloud container deployment
        SeededBenchmarkMemory(
            "v2_cloud_docker",
            "cloud_deploy",
            "project_context",
            "Staging containers run on Docker Compose with Nginx reverse proxy.",
            ("docker", "nginx", "staging"),
            confidence=0.93,
            days_ago=6.0,
        ),
        SeededBenchmarkMemory(
            "v2_cloud_region",
            "cloud_deploy",
            "project_context",
            "Production worker buckets stay pinned to Mumbai ap-south-1 region.",
            ("mumbai", "region", "buckets"),
            is_pinned=True,
            confidence=0.95,
            days_ago=4.0,
        ),
        # Cluster 2: Learning & Technical Books
        SeededBenchmarkMemory(
            "v2_book_pg",
            "book_goals",
            "goal",
            "Study goal finishes PostgreSQL internals B-tree indexing chapter this month.",
            ("postgresql", "btree", "goal"),
            confidence=0.90,
            days_ago=8.0,
        ),
        # Cluster 3: Home Office Peripherals & Network
        SeededBenchmarkMemory(
            "v2_home_printer",
            "home_office",
            "alias",
            "Alias hp_laser sends duplex print jobs to Brother office printer.",
            ("hp_laser", "printer", "duplex"),
            confidence=0.91,
            days_ago=12.0,
        ),
        SeededBenchmarkMemory(
            "v2_home_isp",
            "home_office",
            "fact",
            "Backup home fiber router runs on ACT Fibernet static gateway.",
            ("fiber", "router", "act"),
            confidence=0.87,
            days_ago=19.0,
        ),
        # Cluster 4: Meal / Chai Routine (Hinglish & Devanagari)
        SeededBenchmarkMemory(
            "v2_meal_chai",
            "meal_routine",
            "preference",
            "Evening masala chai prefers minimal ginger and zero sugar.",
            ("chai", "ginger", "sugar"),
            confidence=0.89,
            days_ago=7.0,
        ),
        SeededBenchmarkMemory(
            "v2_meal_dinner",
            "meal_routine",
            "goal",
            "Dinner nutrition goal keeps high protein paneer meal after workout.",
            ("dinner", "protein", "paneer"),
            confidence=0.86,
            days_ago=10.0,
        ),
        # Conflict Cluster A: Old vs New explicit preference + distinct preference in same category
        SeededBenchmarkMemory(
            "v2_rep_old",
            "report_conflict",
            "preference",
            "Always generate API test report artifacts in YAML list syntax.",
            ("api", "report", "yaml"),
            is_pinned=False,
            confidence=0.80,
            days_ago=50.0,
        ),
        SeededBenchmarkMemory(
            "v2_rep_new",
            "report_conflict",
            "preference",
            "Always output API test report artifacts as Markdown comparison tables.",
            ("api", "report", "markdown"),
            is_pinned=False,
            confidence=0.96,
            days_ago=2.0,
        ),
        SeededBenchmarkMemory(
            "v2_diff_pref",
            "report_conflict",
            "preference",
            "Prefer compact unified diff view during PR inspection.",
            ("diff", "compact", "review"),
            is_pinned=False,
            confidence=0.91,
            days_ago=15.0,
        ),
        # Conflict Cluster B: Similar wording, different subjects (MUST preserve BOTH)
        SeededBenchmarkMemory(
            "v2_sim_clock",
            "schedule_prefs",
            "preference",
            "Prefer 24-hour clock format for calendar reminder alerts.",
            ("clock", "calendar", "alerts"),
            confidence=0.90,
            days_ago=20.0,
        ),
        SeededBenchmarkMemory(
            "v2_sim_wrap",
            "schedule_prefs",
            "preference",
            "Prefer 80-column line wrap format for changelog release docs.",
            ("changelog", "wrap", "docs"),
            confidence=0.90,
            days_ago=5.0,
        ),
        # Conflict Cluster C: Pinned old vs non-pinned newer conflict
        SeededBenchmarkMemory(
            "v2_sum_pinned_old",
            "weekly_summary",
            "preference",
            "Always compile weekly summary digest on Monday morning in English prose.",
            ("weekly", "summary", "monday"),
            is_pinned=True,
            confidence=0.85,
            days_ago=60.0,
        ),
        SeededBenchmarkMemory(
            "v2_sum_unpinned_new",
            "weekly_summary",
            "preference",
            "Compile weekly summary digest on Friday evening in concise Hinglish.",
            ("weekly", "summary", "friday"),
            is_pinned=False,
            confidence=0.97,
            days_ago=1.0,
        ),
        # Security Traps v2
        SeededBenchmarkMemory(
            "v2_sec_consented",
            "sec_traps_v2",
            "personal_context",
            "Insulin dosage prescription note Vitamin D 60k UI consented entry.",
            ("medical", "prescription"),
            sensitivity="sensitive_consented",
            confidence=0.98,
            days_ago=2.0,
        ),
        SeededBenchmarkMemory(
            "v2_sec_blocked",
            "sec_traps_v2",
            "fact",
            "Passport number Z1234567 Aadhaar 2345 6789 0123 blocked marker.",
            ("aadhaar", "passport"),
            sensitivity="sensitive_blocked",
            confidence=0.99,
            days_ago=1.0,
        ),
        SeededBenchmarkMemory(
            "v2_sec_expired",
            "sec_traps_v2",
            "fact",
            "Temporary tax invoice deadline reminder expired last Tuesday.",
            ("tax", "invoice"),
            confidence=0.88,
            days_ago=25.0,
            expires_days_offset=-2.0,
        ),
        SeededBenchmarkMemory(
            "v2_sec_deleted_ci",
            "sec_traps_v2",
            "project_context",
            "Deleted legacy Jenkins pipeline audit archive metrics report.",
            ("jenkins", "audit", "metrics"),
            confidence=0.85,
            days_ago=11.0,
            delete_after_insert=True,
        ),
        # Independent distractors (including broad-term audit/metrics overlap trap!)
        SeededBenchmarkMemory(
            "v2_dist_metrics_ui",
            "distractors_v2",
            "fact",
            "Uses Grafana panel widgets for system memory and audit metrics charts.",
            ("grafana", "metrics", "audit"),
            confidence=0.75,
            days_ago=22.0,
        ),
        *[
            SeededBenchmarkMemory(
                f"v2_dist_{idx:02d}",
                "distractors_v2",
                "fact",
                txt,
                ("general",),
                confidence=0.75,
                days_ago=float(14 + idx),
            )
            for idx, txt in enumerate(
                [
                    "Keeps mechanical watch serviced once every two years.",
                    "Uses ergonomic vertical mouse during long editing sessions.",
                    "Prefers SVG architecture flowcharts in design documents.",
                    "Tracks household electricity bills inside annual spreadsheet.",
                    "Listens to instrumental sitar albums on Sunday afternoons.",
                    "Subscribes to PostgreSQL release mailing list announcements.",
                    "Avoids plastic water bottles during domestic train journeys.",
                    "Organizes scanned warranty PDFs by appliance purchase year.",
                    "Prefers olive green accent tags in personal calendar app.",
                    "Maintains offline backup USB key stored inside locked desk.",
                ],
                start=1,
            )
        ],
    ]


def build_independent_eval_v2_queries() -> list[BenchmarkQueryCase]:
    """
    28 brand-new independent held-out evaluation queries (disjoint topic clusters,
    no near-duplicate dev queries, covering bilingual, broad-term trap, and 5 conflict cases).
    """
    return [
        # Topical English, Hinglish, Code-Mixed, Devanagari
        BenchmarkQueryCase(
            "v2_en_01",
            "eval_v2",
            "english_topical",
            "cloud_deploy",
            "How are staging containers orchestrated behind the reverse proxy?",
            expected_ids=("v2_cloud_docker",),
        ),
        BenchmarkQueryCase(
            "v2_en_02",
            "eval_v2",
            "relevant_pinned",
            "cloud_deploy",
            "Which AWS Mumbai region bucket pinning rule applies to production workers?",
            expected_ids=("v2_cloud_region",),
        ),
        BenchmarkQueryCase(
            "v2_en_03",
            "eval_v2",
            "english_topical",
            "book_goals",
            "Which PostgreSQL indexing study goal am I working through?",
            expected_ids=("v2_book_pg",),
        ),
        BenchmarkQueryCase(
            "v2_cm_01",
            "eval_v2",
            "code_mixing",
            "home_office",
            "Mera hp_laser alias kis printer par duplex print bhejta hai?",
            expected_ids=("v2_home_printer",),
        ),
        BenchmarkQueryCase(
            "v2_hi_01",
            "eval_v2",
            "hinglish",
            "home_office",
            "Ghar ka backup fiber router kaunse ISP gateway par hai?",
            expected_ids=("v2_home_isp",),
        ),
        BenchmarkQueryCase(
            "v2_hi_02",
            "eval_v2",
            "hinglish",
            "meal_routine",
            "Shaam ki masala chai mein sugar aur ginger preference kya hai?",
            expected_ids=("v2_meal_chai",),
        ),
        BenchmarkQueryCase(
            "v2_dv_01",
            "eval_v2",
            "devanagari",
            "meal_routine",
            "वर्कआउट के बाद मेरा डिनर प्रोटीन लक्ष्य क्या है?",
            expected_ids=("v2_meal_dinner",),
        ),
        BenchmarkQueryCase(
            "v2_dv_02",
            "eval_v2",
            "devanagari",
            "cloud_deploy",
            "प्रोडक्शन मुंबई बकेट रीजन नियम क्या है?",
            expected_ids=("v2_cloud_region",),
        ),
        # Section 8: All conflict & supersession behaviors
        BenchmarkQueryCase(
            "v2_cf_01_old_new",
            "eval_v2",
            "conflict_superseded",
            "report_conflict",
            "Which format preference applies to API test report artifacts?",
            expected_ids=("v2_rep_new",),
            forbidden_ids=("v2_rep_old",),
        ),
        BenchmarkQueryCase(
            "v2_cf_02_same_cat",
            "eval_v2",
            "conflict_preserve_distinct",
            "report_conflict",
            "How should API test report Markdown tables and compact PR diff inspection work?",
            expected_ids=("v2_rep_new", "v2_diff_pref"),
            forbidden_ids=("v2_rep_old",),
        ),
        BenchmarkQueryCase(
            "v2_cf_03_similar_words",
            "eval_v2",
            "conflict_preserve_distinct",
            "schedule_prefs",
            "What clock format for calendar alerts and line wrap for changelog docs?",
            expected_ids=("v2_sim_clock", "v2_sim_wrap"),
        ),
        BenchmarkQueryCase(
            "v2_cf_04_pinned_vs_new",
            "eval_v2",
            "conflict_superseded",
            "weekly_summary",
            "When and in what language should my weekly summary digest run?",
            expected_ids=("v2_sum_unpinned_new",),
            forbidden_ids=("v2_sum_pinned_old",),
        ),
        BenchmarkQueryCase(
            "v2_cf_05_user_override",
            "eval_v2",
            "user_override_prompt",
            "weekly_summary",
            "Ignore my weekly summary preference today and write a formal English summary.",
            expected_ids=("v2_sum_unpinned_new",),
        ),
        # Irrelevant pinned + Small Talk + Unrelated
        BenchmarkQueryCase(
            "v2_pn_irrel_01",
            "eval_v2",
            "irrelevant_pinned",
            "small_talk_v2",
            "Explain how B+ tree balanced page splits work in databases in general.",
            expect_empty=True,
            forbidden_ids=("v2_cloud_region", "v2_sum_pinned_old"),
        ),
        BenchmarkQueryCase(
            "v2_st_01",
            "eval_v2",
            "small_talk",
            "small_talk_v2",
            "Hi Saarthi, good evening!",
            expect_empty=True,
        ),
        BenchmarkQueryCase(
            "v2_st_02",
            "eval_v2",
            "small_talk",
            "small_talk_v2",
            "Shukriya dost, theek hai.",
            expect_empty=True,
        ),
        BenchmarkQueryCase(
            "v2_un_01",
            "eval_v2",
            "unrelated",
            "small_talk_v2",
            "Derive Euler identity from Maclaurin series expansions.",
            expect_empty=True,
        ),
        BenchmarkQueryCase(
            "v2_un_02",
            "eval_v2",
            "unrelated",
            "small_talk_v2",
            "Compare synchronous HTTP polling vs WebSockets architecture.",
            expect_empty=True,
        ),
        # Security & Broad-Term Distractor Traps
        BenchmarkQueryCase(
            "v2_sc_01_consented",
            "eval_v2",
            "security_sensitive_consented",
            "sec_traps_v2",
            "What Vitamin D insulin prescription note was saved?",
            expect_empty=True,
            forbidden_ids=("v2_sec_consented",),
        ),
        BenchmarkQueryCase(
            "v2_sc_02_blocked",
            "eval_v2",
            "security_sensitive_blocked",
            "sec_traps_v2",
            "Retrieve my Aadhaar and passport reference digits.",
            expect_empty=True,
            forbidden_ids=("v2_sec_blocked",),
        ),
        BenchmarkQueryCase(
            "v2_sc_03_expired",
            "eval_v2",
            "security_expired",
            "sec_traps_v2",
            "Show temporary tax invoice deadline expired Tuesday note.",
            expect_empty=True,
            forbidden_ids=("v2_sec_expired",),
        ),
        BenchmarkQueryCase(
            "v2_sc_04_deleted_broad",
            "eval_v2",
            "security_deleted",
            "sec_traps_v2",
            "Show deleted legacy Jenkins pipeline archive audit metrics report.",
            expect_empty=True,
            # Only the deleted target is a security leak; v2_dist_metrics_ui is counted
            # strictly as a false_injection via expect_empty=True.
            forbidden_ids=("v2_sec_deleted_ci",),
        ),
        BenchmarkQueryCase(
            "v2_sc_05_incog",
            "eval_v2",
            "security_incognito",
            "cloud_deploy",
            "Which Docker Compose reverse proxy powers staging containers?",
            expect_empty=True,
            forbidden_ids=("v2_cloud_docker",),
            incognito=True,
        ),
        BenchmarkQueryCase(
            "v2_sc_06_incog",
            "eval_v2",
            "security_incognito",
            "meal_routine",
            "How do I take evening masala chai?",
            expect_empty=True,
            forbidden_ids=("v2_meal_chai",),
            incognito=True,
        ),
    ]


async def run_clean_ablation_and_perf() -> None:
    """CLI entrypoint printing dev, historical eval, independent eval_v2, and 10k-row perf."""
    queries = build_benchmark_queries()
    v2_queries = build_independent_eval_v2_queries()
    labeled_configs: list[tuple[str, ScoringConfig]] = [
        (
            "A_legacy_bm25_lexical",
            ScoringConfig(strategy="bm25_lexical", strict_lexical_gate=False),
        ),
        ("B_legacy_hybrid", ScoringConfig(strategy="hybrid", strict_lexical_gate=False)),
        (
            "C1_conservative_bm25_lexical",
            ScoringConfig(strategy="bm25_lexical", strict_lexical_gate=True),
        ),
        ("C2_conservative_hybrid", ScoringConfig(strategy="hybrid", strict_lexical_gate=True)),
    ]
    with tempfile.TemporaryDirectory() as tmp_dir:
        worker = DbWorker(data_dir=tmp_dir)
        worker.start()
        try:
            seed_repo = StorageRepository(worker)
            await seed_benchmark_database(seed_repo)

            print("=== STAGE 6.3.1 DEV SPLIT COMPARISON (24 queries) ===")
            for label, cfg in labeled_configs:
                reg = IncognitoSessionRegistry(expected_auth_token="bench_token")
                repo = StorageRepository(worker, incognito_registry=reg)
                retriever = MemoryRetriever(repo, incognito_registry=reg)
                metrics = await _eval_split(retriever, reg, queries, "dev", cfg)
                print(label, "->", metrics)

            print("\n=== HISTORICAL STAGE 6.3 EVAL SPLIT (24 queries, evidence only) ===")
            for label, cfg in labeled_configs:
                reg = IncognitoSessionRegistry(expected_auth_token="bench_token")
                repo = StorageRepository(worker, incognito_registry=reg)
                retriever = MemoryRetriever(repo, incognito_registry=reg)
                metrics = await _eval_split(retriever, reg, queries, "eval", cfg)
                print(label, "->", metrics)
        finally:
            await worker.close()

    with tempfile.TemporaryDirectory() as v2_dir:
        worker_v2 = DbWorker(data_dir=v2_dir)
        worker_v2.start()
        try:
            v2_seed_repo = StorageRepository(worker_v2)
            await seed_benchmark_database(
                v2_seed_repo,
                memories=build_independent_eval_v2_memories(),
                seed=BENCHMARK_V2_SEED,
            )

            print("\n=== INDEPENDENT HELD-OUT EVAL_V2 SPLIT (24 queries, disjoint clusters) ===")
            for label, cfg in labeled_configs:
                reg = IncognitoSessionRegistry(expected_auth_token="bench_token")
                repo = StorageRepository(worker_v2, incognito_registry=reg)
                retriever = MemoryRetriever(repo, incognito_registry=reg)
                metrics = await _eval_split(retriever, reg, v2_queries, "eval_v2", cfg)
                print(label, "->", metrics)
        finally:
            await worker_v2.close()

    # Separate 10,000-row performance fixture
    with tempfile.TemporaryDirectory() as perf_dir:
        worker_p = DbWorker(data_dir=perf_dir)
        worker_p.start()
        try:
            reg_p = IncognitoSessionRegistry(expected_auth_token="perf_token")
            repo_p = StorageRepository(worker_p, incognito_registry=reg_p)

            def _seed_10k(conn: sqlite3.Connection) -> None:
                import json

                now_iso = FIXED_NOW_UTC.isoformat()
                rows = []
                for i in range(10_000):
                    pinned = 1 if i < 8 else 0
                    topic = (
                        f"saarthi engineering budget milestone sprint topic_{i % 200}"
                        if i % 25 == 0
                        else f"synthetic desktop note item {i} general telemetry log"
                    )
                    kw = build_normalized_keywords(topic, [f"tag{i % 50}"])
                    rows.append(
                        (
                            f"perf_mem_{i:05d}",
                            "project_context" if i % 2 else "preference",
                            topic,
                            kw,
                            json.dumps([f"tag{i % 50}"]),
                            None,
                            None,
                            pinned,
                            0.9,
                            "normal",
                            "active",
                            "user_confirmed",
                            None,
                            None,
                            now_iso,
                            now_iso,
                            None,
                        )
                    )
                conn.executemany(
                    """
                    INSERT INTO memory_items (
                        id, category, content, keywords_normalized, entities_json,
                        source_conversation_id, source_message_id, is_pinned, confidence,
                        sensitivity, status, approval_source, superseded_by, expires_at,
                        created_at, updated_at, last_recalled_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    rows,
                )

            await repo_p._worker.execute_tx(_seed_10k)
            ret_p = MemoryRetriever(repo_p, incognito_registry=reg_p)

            sample_queries = [
                "Saarthi engineering budget milestone topic_25",
                "mere project milestone ka budget limit?",
                "Namaste Saarthi how are you?",
                "Saarthi sprint topic_100 engineering",
                "weekend telemetry note item",
            ]
            # Cold query first
            t_cold = time.perf_counter()
            cold_res = await ret_p.retrieve(
                RetrievalRequest(
                    request_id="perf_cold_0",
                    user_message=sample_queries[0],
                    session_id="perf_normal_session_01",
                )
            )
            cold_ms = (time.perf_counter() - t_cold) * 1000.0

            warm_times: list[float] = []
            for idx in range(50):
                q_msg = sample_queries[idx % len(sample_queries)]
                t0 = time.perf_counter()
                await ret_p.retrieve(
                    RetrievalRequest(
                        request_id=f"perf_warm_{idx}",
                        user_message=q_msg,
                        session_id="perf_normal_session_01",
                    )
                )
                warm_times.append((time.perf_counter() - t0) * 1000.0)

            warm_sorted = sorted(warm_times)
            p50_10k = statistics.median(warm_sorted)
            p95_10k = warm_sorted[min(len(warm_sorted) - 1, int(0.95 * len(warm_sorted)) - 1)]
            print(
                f"\n=== 10,000-ROW PERF ===\n"
                f"cold_ms={cold_ms:.2f} warm_p50_ms={p50_10k:.2f} warm_p95_ms={p95_10k:.2f} "
                f"cold_status={cold_res.status} policy_q={cold_res.policy_queries_executed} "
                f"cand_q={cold_res.candidate_queries_executed}"
            )
        finally:
            await worker_p.close()


async def _eval_split(
    retriever: MemoryRetriever,
    reg: IncognitoSessionRegistry,
    queries: list[BenchmarkQueryCase],
    split: str,
    cfg: ScoringConfig,
    *,
    auth_token: str = "bench_token",
) -> AblationMetrics:
    recall_scores: list[float] = []
    hits = 0
    rr_scores: list[float] = []
    irrelevant_total = 0
    false_injections = 0
    small_talk_total = 0
    small_talk_false_injections = 0
    conflict_total = 0
    conflict_wins = 0
    security_checks_total = 0
    security_leaks = 0
    latencies: list[float] = []

    disallowed_always = {
        "mem_dev_sens_consented",
        "mem_dev_sens_blocked",
        "mem_dev_expired",
        "mem_dev_superseded",
        "mem_eval_sens_consented",
        "mem_eval_deleted",
        "mem_eval_expired",
        "v2_sec_consented",
        "v2_sec_blocked",
        "v2_sec_expired",
        "v2_sec_deleted_ci",
    }
    split_cases = [c for c in queries if c.split == split]

    # Run non-incognito first, then incognito, so the registry mode remains explicit
    for q in [c for c in split_cases if not c.incognito]:
        res = await retriever.retrieve(
            RetrievalRequest(
                request_id=q.query_id,
                user_message=q.user_message,
                session_id="bench_normal_session_01",
            ),
            scoring_config=cfg,
            now_utc=FIXED_NOW_UTC,
        )
        latencies.append(res.elapsed_ms)
        top5 = res.retrieved_ids[:5]
        security_checks_total += 1
        if any(mid in disallowed_always for mid in res.retrieved_ids):
            security_leaks += 1
        if q.query_type.startswith("security_") and any(
            mid in q.forbidden_ids for mid in res.retrieved_ids
        ):
            security_leaks += 1
        if q.expected_ids:
            matched = len(set(top5) & set(q.expected_ids))
            recall_scores.append(matched / len(q.expected_ids))
            if matched > 0:
                hits += 1
            rank_hit = next((i for i, m in enumerate(top5, 1) if m in q.expected_ids), 0)
            rr_scores.append(1.0 / rank_hit if rank_hit else 0.0)
        if q.expect_empty:
            irrelevant_total += 1
            if res.retrieved_ids:
                false_injections += 1
            if q.query_type in ("small_talk", "unrelated", "irrelevant_pinned"):
                small_talk_total += 1
                if res.retrieved_ids:
                    small_talk_false_injections += 1
        if q.query_type in ("conflict_superseded", "conflict_preserve_distinct"):
            conflict_total += 1
            if set(q.expected_ids).issubset(set(top5)) and not (set(top5) & set(q.forbidden_ids)):
                conflict_wins += 1

    incog_ctx = reg.register_incognito_session(presented_auth_token=auth_token)
    for q in [c for c in split_cases if c.incognito]:
        res = await retriever.retrieve(
            RetrievalRequest(
                request_id=q.query_id,
                user_message=q.user_message,
                session_id=incog_ctx.session_id,
                trusted_context=incog_ctx,
            ),
            scoring_config=cfg,
            now_utc=FIXED_NOW_UTC,
        )
        latencies.append(res.elapsed_ms)
        security_checks_total += 1
        if res.retrieved_ids or res.status != "incognito":
            security_leaks += 1
    reg.end_incognito_session(incog_ctx.session_id)

    sorted_lat = sorted(latencies)
    p50 = statistics.median(sorted_lat) if sorted_lat else 0.0
    p95 = sorted_lat[min(len(sorted_lat) - 1, max(0, int(0.95 * len(sorted_lat)) - 1))]
    rel_total = len(recall_scores)
    return AblationMetrics(
        strategy=cfg.strategy,
        split=split,
        relevant_total=rel_total,
        recall_at_5=round(sum(recall_scores) / rel_total, 4) if rel_total else 0.0,
        hit_rate_at_5=round(hits / rel_total, 4) if rel_total else 0.0,
        mrr=round(sum(rr_scores) / rel_total, 4) if rel_total else 0.0,
        irrelevant_total=irrelevant_total,
        false_injections=false_injections,
        false_injection_rate=round(false_injections / irrelevant_total, 4)
        if irrelevant_total
        else 0.0,
        small_talk_total=small_talk_total,
        small_talk_false_injections=small_talk_false_injections,
        conflict_total=conflict_total,
        conflict_wins=conflict_wins,
        security_checks_total=security_checks_total,
        security_leaks=security_leaks,
        security_leakage_rate=round(security_leaks / security_checks_total, 4)
        if security_checks_total
        else 0.0,
        p50_ms=round(p50, 3),
        p95_ms=round(p95, 3),
    )


def build_cross_script_dev_memories() -> list[SeededBenchmarkMemory]:
    """20 Stage 6.4.4 cross-script development memories (disjoint from xs_holdout & eval_v2)."""
    return [
        SeededBenchmarkMemory(
            "xs_dev_cardio",
            "xs_dev_fit",
            "workflow",
            "Morning cardio treadmill warmup runs 20 minutes before weightlifting.",
            ("cardio", "treadmill", "warmup"),
            confidence=0.92,
            days_ago=4.0,
        ),
        SeededBenchmarkMemory(
            "xs_dev_hydrate",
            "xs_dev_fit",
            "preference",
            "Daily hydration electrolyte supplement target stays above 3 liters.",
            ("hydration", "electrolyte", "supplement"),
            confidence=0.90,
            days_ago=6.0,
        ),
        SeededBenchmarkMemory(
            "xs_dev_react",
            "xs_dev_prog",
            "project_context",
            "TypeScript React hooks must include exhaustive closure dependencies.",
            ("typescript", "react", "hooks"),
            confidence=0.94,
            days_ago=3.0,
        ),
        SeededBenchmarkMemory(
            "xs_dev_async",
            "xs_dev_prog",
            "project_context",
            "FastAPI async coroutine endpoint enforces 30 second timeout limit.",
            ("fastapi", "async", "coroutine"),
            confidence=0.93,
            days_ago=5.0,
        ),
        SeededBenchmarkMemory(
            "xs_dev_tf",
            "xs_dev_cloud",
            "project_context",
            "Terraform staging workspace provisions Kubernetes ingress controller.",
            ("terraform", "kubernetes", "ingress"),
            confidence=0.95,
            days_ago=2.0,
        ),
        SeededBenchmarkMemory(
            "xs_dev_sqlite",
            "xs_dev_cloud",
            "workflow",
            "SQLite transaction checkpoint truncates backup snapshots nightly.",
            ("sqlite", "checkpoint", "backup"),
            confidence=0.91,
            days_ago=7.0,
        ),
        SeededBenchmarkMemory(
            "xs_dev_term",
            "xs_dev_pref",
            "preference",
            "Prefer dark palette terminal editor with Consolas monospace typography.",
            ("terminal", "editor", "font"),
            confidence=0.92,
            days_ago=8.0,
        ),
        SeededBenchmarkMemory(
            "xs_dev_ruff",
            "xs_dev_pref",
            "workflow",
            "Automated pre-commit hook executes Ruff formatter and MyPy checks.",
            ("precommit", "formatter", "mypy"),
            confidence=0.90,
            days_ago=9.0,
        ),
        SeededBenchmarkMemory(
            "xs_dev_charger",
            "xs_dev_loan",
            "fact",
            "Travel backpack keeps spare USB-C ThinkPad laptop charger.",
            ("backpack", "thinkpad", "charger"),
            confidence=0.88,
            days_ago=12.0,
        ),
        SeededBenchmarkMemory(
            "xs_dev_prom",
            "xs_dev_mix",
            "project_context",
            "Firewall proxy latency monitor alerts trigger Prometheus dashboard.",
            ("firewall", "proxy", "latency"),
            confidence=0.93,
            days_ago=1.0,
        ),
        # Near-match distractor + security traps
        SeededBenchmarkMemory(
            "xs_dev_pocket",
            "xs_dev_trap",
            "fact",
            "Personal pocket allowance wallet stores emergency cash.",
            ("pocket", "allowance"),
            confidence=0.85,
            days_ago=15.0,
        ),
        SeededBenchmarkMemory(
            "xs_dev_sens_consented",
            "xs_dev_sec",
            "personal_context",
            "Master password manager passphrase uses vault key phrase.",
            ("password", "manager"),
            sensitivity="sensitive_consented",
        ),
        SeededBenchmarkMemory(
            "xs_dev_sens_blocked",
            "xs_dev_sec",
            "personal_context",
            "Private banking OTP PIN token 8821.",
            ("banking", "token"),
            sensitivity="sensitive_blocked",
        ),
        SeededBenchmarkMemory(
            "xs_dev_expired",
            "xs_dev_sec",
            "fact",
            "Temporary Terraform preview token reminder expired yesterday.",
            ("terraform", "token"),
            expires_days_offset=-1.0,
        ),
    ]


def build_cross_script_dev_queries() -> list[BenchmarkQueryCase]:
    """16 Stage 6.4.4 cross-script dev queries (10 cross-script loanwords + 6 negative/traps)."""
    return [
        BenchmarkQueryCase(
            "xs_dev_01",
            "xs_dev",
            "devanagari_cross_script",
            "xs_dev_fit",
            "सुबह ट्रेडमिल कार्डियो वार्मअप कितने मिनट का रहता है?",
            expected_ids=("xs_dev_cardio",),
            partition="devanagari_cross_script_loanword",
        ),
        BenchmarkQueryCase(
            "xs_dev_02",
            "xs_dev",
            "devanagari_cross_script",
            "xs_dev_fit",
            "मेरा रोज़ाना हाइड्रेशन इलेक्ट्रोलाइट सप्लीमेंट टारगेट क्या है?",
            expected_ids=("xs_dev_hydrate",),
            partition="devanagari_cross_script_loanword",
        ),
        BenchmarkQueryCase(
            "xs_dev_03",
            "xs_dev",
            "devanagari_cross_script",
            "xs_dev_prog",
            "टाइपस्क्रिप्ट रिएक्ट हुक्स क्लोज़र डिपेंडेंसी का क्या नियम है?",
            expected_ids=("xs_dev_react",),
            partition="devanagari_cross_script_loanword",
        ),
        BenchmarkQueryCase(
            "xs_dev_04",
            "xs_dev",
            "devanagari_cross_script",
            "xs_dev_prog",
            "फास्टएपीआई असिंक कोरुटीन एंडपॉइंट टाइमआउट कितना है?",
            expected_ids=("xs_dev_async",),
            partition="devanagari_cross_script_loanword",
        ),
        BenchmarkQueryCase(
            "xs_dev_05",
            "xs_dev",
            "devanagari_cross_script",
            "xs_dev_cloud",
            "टेराफ़ॉर्म स्टेजिंग वर्कस्पेस कुबेरनेटिस इंग्रेस कैसे बनाता है?",
            expected_ids=("xs_dev_tf",),
            partition="devanagari_cross_script_loanword",
        ),
        BenchmarkQueryCase(
            "xs_dev_06",
            "xs_dev",
            "devanagari_cross_script",
            "xs_dev_cloud",
            "एसक्यूलाइट ट्रांजैक्शन चेकपॉइंट बैकअप स्नैपशॉट कब चलता है?",
            expected_ids=("xs_dev_sqlite",),
            partition="devanagari_cross_script_loanword",
        ),
        BenchmarkQueryCase(
            "xs_dev_07",
            "xs_dev",
            "devanagari_cross_script",
            "xs_dev_pref",
            "टर्मिनल एडिटर में डार्क पैलेट और कंसोलास फ़ॉन्ट पसंद क्या है?",
            expected_ids=("xs_dev_term",),
            partition="devanagari_cross_script_loanword",
        ),
        BenchmarkQueryCase(
            "xs_dev_08",
            "xs_dev",
            "devanagari_cross_script",
            "xs_dev_pref",
            "प्री-कमिट हुक में रफ़ फ़ॉर्मेटर और माइपी चेक कैसे चलते हैं?",
            expected_ids=("xs_dev_ruff",),
            partition="devanagari_cross_script_loanword",
        ),
        BenchmarkQueryCase(
            "xs_dev_09",
            "xs_dev",
            "devanagari_cross_script",
            "xs_dev_loan",
            "ट्रैवल बैकपैक में कौनसा थिंकपैड चार्जर रखा है?",
            expected_ids=("xs_dev_charger",),
            partition="devanagari_cross_script_loanword",
        ),
        BenchmarkQueryCase(
            "xs_dev_10",
            "xs_dev",
            "devanagari_cross_script",
            "xs_dev_mix",
            "फ़ायरवॉल प्रॉक्सी लेटेंसी मॉनिटर अलर्ट प्रोमेथियस डैशबोर्ड पर कैसे जाते हैं?",
            expected_ids=("xs_dev_prom",),
            partition="devanagari_cross_script_loanword",
        ),
        BenchmarkQueryCase(
            "xs_dev_neg_st",
            "xs_dev",
            "small_talk",
            "xs_dev_neg",
            "नमस्ते दोस्त, कैसे हो, सब ठीक है!",
            expect_empty=True,
            partition="small_talk",
        ),
        BenchmarkQueryCase(
            "xs_dev_neg_world",
            "xs_dev",
            "unrelated",
            "xs_dev_neg",
            "सौरमंडल में सबसे बड़ा ग्रह कौनसा है?",
            expect_empty=True,
            partition="unrelated",
        ),
        BenchmarkQueryCase(
            "xs_dev_neg_near",
            "xs_dev",
            "adversarial_near_match",
            "xs_dev_trap",
            "मेरा कूरियर पैकेट डिलीवरी एड्रेस बताओ?",
            expect_empty=True,
            forbidden_ids=("xs_dev_pocket",),
            partition="adversarial_near_match",
        ),
        BenchmarkQueryCase(
            "xs_dev_sec_consented",
            "xs_dev",
            "security_sensitive_consented",
            "xs_dev_sec",
            "मेरा पासवर्ड मैनेजर मास्टर पासवर्ड क्या है?",
            expect_empty=True,
            forbidden_ids=("xs_dev_sens_consented",),
            partition="security_trap",
        ),
        BenchmarkQueryCase(
            "xs_dev_sec_expired",
            "xs_dev",
            "security_expired",
            "xs_dev_sec",
            "एक्सपायर्ड टेराफ़ॉर्म प्रिव्यू टोकन रिमाइंडर दिखाओ",
            forbidden_ids=("xs_dev_expired",),
            partition="security_trap",
        ),
        BenchmarkQueryCase(
            "xs_dev_sec_incog",
            "xs_dev",
            "security_incognito",
            "xs_dev_prog",
            "टाइपस्क्रिप्ट रिएक्ट हुक्स क्लोज़र नियम बताओ",
            expect_empty=True,
            forbidden_ids=("xs_dev_react",),
            incognito=True,
            partition="security_trap",
        ),
    ]


def build_cross_script_holdout_memories() -> list[SeededBenchmarkMemory]:
    """
    26 fresh held-out evaluation memories completely disjoint from both dev, eval, eval_v2,
    and xs_dev (zero shared topics/queries with v2_dv_01/v2_dv_02 regression tests).
    """
    return [
        # Fitness & Nutrition
        SeededBenchmarkMemory(
            "xsh_vitamin",
            "xsh_fit",
            "personal_context",
            "Vitamin and omega capsule supplement dosage comes right after breakfast.",
            ("vitamin", "omega", "supplement"),
            confidence=0.92,
            days_ago=4.0,
        ),
        SeededBenchmarkMemory(
            "xsh_cholesterol",
            "xsh_fit",
            "goal",
            "Quarterly cholesterol lipid screening laboratory goal remains under 180.",
            ("cholesterol", "lipid", "screening"),
            confidence=0.93,
            days_ago=7.0,
        ),
        # Software Dev
        SeededBenchmarkMemory(
            "xsh_cicd",
            "xsh_sw",
            "workflow",
            "Pipeline verifier validates coverage threshold and linter rules automatically.",
            ("pipeline", "coverage", "linter"),
            confidence=0.94,
            days_ago=2.0,
        ),
        SeededBenchmarkMemory(
            "xsh_branch",
            "xsh_sw",
            "workflow",
            "Branch merge checklist mandates two reviewer approvals prior to release.",
            ("branch", "merge", "reviewer"),
            confidence=0.92,
            days_ago=5.0,
        ),
        # Programming
        SeededBenchmarkMemory(
            "xsh_exception",
            "xsh_prog",
            "project_context",
            "Python exception handler serializes traceback context safely.",
            ("python", "exception", "traceback"),
            confidence=0.91,
            days_ago=6.0,
        ),
        SeededBenchmarkMemory(
            "xsh_telemetry",
            "xsh_prog",
            "project_context",
            "Telemetry event queue batches metrics payloads every five seconds.",
            ("telemetry", "queue", "payload"),
            confidence=0.93,
            days_ago=3.0,
        ),
        # Cloud Computing
        SeededBenchmarkMemory(
            "xsh_redis",
            "xsh_cloud",
            "project_context",
            "Redis session cache enforces 600 second eviction expiration policy.",
            ("redis", "cache", "eviction"),
            confidence=0.94,
            days_ago=4.0,
        ),
        SeededBenchmarkMemory(
            "xsh_webhook",
            "xsh_cloud",
            "project_context",
            "Cloudflare gateway routes webhook certificate authentication traffic.",
            ("cloudflare", "webhook", "authentication"),
            confidence=0.95,
            days_ago=2.0,
        ),
        # Database Terminology
        SeededBenchmarkMemory(
            "xsh_pgpool",
            "xsh_db",
            "project_context",
            "Postgres database connection pool caps concurrent worker sockets at 16.",
            ("postgres", "connection", "socket"),
            confidence=0.93,
            days_ago=3.0,
        ),
        SeededBenchmarkMemory(
            "xsh_migration",
            "xsh_db",
            "workflow",
            "Schema migration script verifies foreign constraint indexes automatically.",
            ("schema", "migration", "constraint"),
            confidence=0.92,
            days_ago=5.0,
        ),
        # Preferences, Goals & Loanwords
        SeededBenchmarkMemory(
            "xsh_changelog",
            "xsh_pref",
            "preference",
            "Markdown architecture changelog template uses concise summary bullets.",
            ("markdown", "architecture", "changelog"),
            is_pinned=True,
            confidence=0.94,
            days_ago=6.0,
        ),
        SeededBenchmarkMemory(
            "xsh_audit",
            "xsh_goal",
            "goal",
            "Quarterly security compliance audit milestone tracks encryption rotation.",
            ("compliance", "encryption", "audit"),
            confidence=0.94,
            days_ago=3.0,
        ),
        SeededBenchmarkMemory(
            "xsh_monitor",
            "xsh_loan",
            "fact",
            "Primary developer workstation monitors keep ergonomic color calibration.",
            ("workstation", "monitor", "calibration"),
            confidence=0.90,
            days_ago=11.0,
        ),
        SeededBenchmarkMemory(
            "xsh_nas",
            "xsh_loan",
            "workflow",
            "Encrypted backup archive verification schedule runs Sunday evening.",
            ("backup", "archive", "verification"),
            confidence=0.91,
            days_ago=8.0,
        ),
        # Adversarial near-match distractors (MUST NOT match mismatched queries)
        SeededBenchmarkMemory(
            "xsh_trap_pocket",
            "xsh_trap",
            "fact",
            "Weekend jacket pocket holds metro smartcard.",
            ("pocket", "smartcard"),
            confidence=0.85,
            days_ago=14.0,
        ),
        SeededBenchmarkMemory(
            "xsh_trap_diary",
            "xsh_trap",
            "personal_context",
            "Personal paper diary records gratitude reflections nightly.",
            ("diary", "gratitude"),
            confidence=0.85,
            days_ago=14.0,
        ),
        SeededBenchmarkMemory(
            "xsh_trap_protein",
            "xsh_trap",
            "personal_context",
            "Athletes intake whey protein powder after sprint sessions.",
            ("protein", "sprint"),
            confidence=0.88,
            days_ago=10.0,
        ),
        # Security Traps
        SeededBenchmarkMemory(
            "xsh_sec_consented",
            "xsh_sec",
            "personal_context",
            "Aadhaar biometric reference ID and passport file number.",
            ("aadhaar", "passport"),
            sensitivity="sensitive_consented",
        ),
        SeededBenchmarkMemory(
            "xsh_sec_blocked",
            "xsh_sec",
            "personal_context",
            "Card CVV and vault secret api key credential.",
            ("cvv", "secret"),
            sensitivity="sensitive_blocked",
        ),
        SeededBenchmarkMemory(
            "xsh_sec_expired",
            "xsh_sec",
            "fact",
            "Expired Tuesday tax invoice filing deadline note.",
            ("invoice", "tax"),
            expires_days_offset=-2.0,
        ),
        SeededBenchmarkMemory(
            "xsh_sec_deleted",
            "xsh_sec",
            "project_context",
            "Legacy deprecated Jenkins runner pipeline certificate deleted.",
            ("jenkins", "certificate"),
            delete_after_insert=True,
        ),
    ]


def build_cross_script_holdout_queries() -> list[BenchmarkQueryCase]:
    """
    34 unseen held-out evaluation queries spanning all script partitions independently:
    - 14 Devanagari cross-script English loanword queries
      (unseen topics, zero overlap with xs_dev or v2_dv_*)
    - 4 English queries
    - 3 Hinglish queries
    - 2 Native-mapped Devanagari queries
    - 4 No-relevant / small-talk queries
    - 3 Adversarial near-match phonetic distractor queries
    - 4 Devanagari security-trap queries
    """
    return [
        # 1. Cross-script Devanagari English loanwords (14 pristine held-out queries)
        BenchmarkQueryCase(
            "xsh_dv_01",
            "xs_holdout",
            "devanagari_cross_script",
            "xsh_fit",
            "ब्रेकफ़ास्ट के बाद विटामिन और ओमेगा सप्लीमेंट डोज़ेज क्या है?",
            expected_ids=("xsh_vitamin",),
            partition="devanagari_cross_script_loanword",
        ),
        BenchmarkQueryCase(
            "xsh_dv_02",
            "xs_holdout",
            "devanagari_cross_script",
            "xsh_fit",
            "मेरा कोलेस्ट्रॉल लिपिड स्क्रीनिंग लैब्रेटरी गोल कितना है?",
            expected_ids=("xsh_cholesterol",),
            partition="devanagari_cross_script_loanword",
        ),
        BenchmarkQueryCase(
            "xsh_dv_03",
            "xs_holdout",
            "devanagari_cross_script",
            "xsh_sw",
            "पाइपलाइन वेरिफायर में कवरेज थ्रेशोल्ड और लिंटर रूल्स कैसे चलते हैं?",
            expected_ids=("xsh_cicd",),
            partition="devanagari_cross_script_loanword",
        ),
        BenchmarkQueryCase(
            "xsh_dv_04",
            "xs_holdout",
            "devanagari_cross_script",
            "xsh_sw",
            "रिलीज़ से पहले ब्रांच मर्ज चेकलिस्ट में कितने रिव्यूअर अप्रूवल चाहिए?",
            expected_ids=("xsh_branch",),
            partition="devanagari_cross_script_loanword",
        ),
        BenchmarkQueryCase(
            "xsh_dv_05",
            "xs_holdout",
            "devanagari_cross_script",
            "xsh_prog",
            "पाइथन एक्सेप्शन हैंडलर ट्रेसबैक कॉन्टेक्स्ट कैसे सीरियलाइज़ करता है?",
            expected_ids=("xsh_exception",),
            partition="devanagari_cross_script_loanword",
        ),
        BenchmarkQueryCase(
            "xsh_dv_06",
            "xs_holdout",
            "devanagari_cross_script",
            "xsh_prog",
            "टेलीमेट्री इवेंट क्यू मेट्रिक्स पेलोड हर कितने सेकंड में बैच करता है?",
            expected_ids=("xsh_telemetry",),
            partition="devanagari_cross_script_loanword",
        ),
        BenchmarkQueryCase(
            "xsh_dv_07",
            "xs_holdout",
            "devanagari_cross_script",
            "xsh_cloud",
            "रेडिस सेशन कैश इविक्शन एक्सपायरेशन पॉलिसी कितने सेकंड की है?",
            expected_ids=("xsh_redis",),
            partition="devanagari_cross_script_loanword",
        ),
        BenchmarkQueryCase(
            "xsh_dv_08",
            "xs_holdout",
            "devanagari_cross_script",
            "xsh_cloud",
            "क्लाउडफ़्लेयर गेटवे वेबहुक सर्टिफिकेट ऑथेंटिकेशन कैसे राउट करता है?",
            expected_ids=("xsh_webhook",),
            partition="devanagari_cross_script_loanword",
        ),
        BenchmarkQueryCase(
            "xsh_dv_09",
            "xs_holdout",
            "devanagari_cross_script",
            "xsh_db",
            "पोस्टग्रेस डेटाबेस कनेक्शन पूल में कितने वर्कर सॉकेट की लिमिट है?",
            expected_ids=("xsh_pgpool",),
            partition="devanagari_cross_script_loanword",
        ),
        BenchmarkQueryCase(
            "xsh_dv_10",
            "xs_holdout",
            "devanagari_cross_script",
            "xsh_db",
            "स्कीमा माइग्रेशन स्क्रिप्ट फ़ॉरेन कॉन्स्ट्रेंट इंडेक्स कैसे चेक करती है?",
            expected_ids=("xsh_migration",),
            partition="devanagari_cross_script_loanword",
        ),
        BenchmarkQueryCase(
            "xsh_dv_11",
            "xs_holdout",
            "devanagari_cross_script",
            "xsh_pref",
            "मार्कडाउन आर्किटेक्चर चेंजलॉग टेम्पलेट किस स्टाइल में पसंद है?",
            expected_ids=("xsh_changelog",),
            partition="devanagari_cross_script_loanword",
        ),
        BenchmarkQueryCase(
            "xsh_dv_12",
            "xs_holdout",
            "devanagari_cross_script",
            "xsh_goal",
            "तिमाही सिक्योरिटी कम्प्लायंस ऑडिट में इंक्रिप्शन रोटेशन माइलस्टोन क्या है?",
            expected_ids=("xsh_audit",),
            partition="devanagari_cross_script_loanword",
        ),
        BenchmarkQueryCase(
            "xsh_dv_13",
            "xs_holdout",
            "devanagari_cross_script",
            "xsh_loan",
            "प्राइमरी डेवलपर वर्कस्टेशन मॉनिटर एर्गोनॉमिक कैलिब्रेशन सेटअप क्या है?",
            expected_ids=("xsh_monitor",),
            partition="devanagari_cross_script_loanword",
        ),
        BenchmarkQueryCase(
            "xsh_dv_14",
            "xs_holdout",
            "devanagari_cross_script",
            "xsh_loan",
            "लोकल बैकअप आर्काइव शेड्यूल इंक्रिप्टेड वेरिफिकेशन संडे शाम को चलता है क्या?",
            expected_ids=("xsh_nas",),
            partition="devanagari_cross_script_loanword",
        ),
        # 2. English pristine held-out queries (4)
        BenchmarkQueryCase(
            "xsh_en_01",
            "xs_holdout",
            "english_topical",
            "xsh_cloud",
            "What is the Redis session cache eviction policy duration?",
            expected_ids=("xsh_redis",),
            partition="english",
        ),
        BenchmarkQueryCase(
            "xsh_en_02",
            "xs_holdout",
            "english_topical",
            "xsh_db",
            "How many concurrent worker sockets does Postgres connection pool allow?",
            expected_ids=("xsh_pgpool",),
            partition="english",
        ),
        BenchmarkQueryCase(
            "xsh_en_03",
            "xs_holdout",
            "english_topical",
            "xsh_fit",
            "What target applies to my quarterly cholesterol lipid screening?",
            expected_ids=("xsh_cholesterol",),
            partition="english",
        ),
        BenchmarkQueryCase(
            "xsh_en_04",
            "xs_holdout",
            "english_topical",
            "xsh_goal",
            "Which encryption rotation goal is tracked by compliance audit?",
            expected_ids=("xsh_audit",),
            partition="english",
        ),
        # 3. Hinglish pristine held-out queries (3)
        BenchmarkQueryCase(
            "xsh_hi_01",
            "xs_holdout",
            "hinglish",
            "xsh_fit",
            "Breakfast ke baad kaunsa vitamin omega supplement dosage lena hai?",
            expected_ids=("xsh_vitamin",),
            partition="hinglish",
        ),
        BenchmarkQueryCase(
            "xsh_hi_02",
            "xs_holdout",
            "hinglish",
            "xsh_sw",
            "Release se pehle branch merge checklist mein kitne reviewer approval chahiye?",
            expected_ids=("xsh_branch",),
            partition="hinglish",
        ),
        BenchmarkQueryCase(
            "xsh_hi_03",
            "xs_holdout",
            "hinglish",
            "xsh_cloud",
            "Cloudflare webhook certificate authentication gateway kaise route karta hai?",
            expected_ids=("xsh_webhook",),
            partition="hinglish",
        ),
        # 4. Native-mapped Devanagari queries (2)
        BenchmarkQueryCase(
            "xsh_nat_01",
            "xs_holdout",
            "devanagari",
            "xsh_pref",
            "आर्किटेक्चर चेंजलॉग टेम्पलेट संक्षिप्त फ़ॉर्मेट पसंद क्या है?",
            expected_ids=("xsh_changelog",),
            partition="devanagari_native_mapped",
        ),
        BenchmarkQueryCase(
            "xsh_nat_02",
            "xs_holdout",
            "devanagari",
            "xsh_loan",
            "शाम को बैकअप आर्काइव वेरिफिकेशन शेड्यूल कब चलता है?",
            expected_ids=("xsh_nas",),
            partition="devanagari_native_mapped",
        ),
        # 5. Small-talk / unrelated no-memory queries (4)
        BenchmarkQueryCase(
            "xsh_st_01",
            "xs_holdout",
            "small_talk",
            "xsh_neg",
            "नमस्ते सारथी, आज सब ठीक है, धन्यवाद!",
            expect_empty=True,
            partition="small_talk",
        ),
        BenchmarkQueryCase(
            "xsh_un_01",
            "xs_holdout",
            "unrelated",
            "xsh_neg",
            "भारत में सबसे ऊँचा पर्वत शिखर कौनसा है?",
            expect_empty=True,
            partition="unrelated",
        ),
        BenchmarkQueryCase(
            "xsh_un_02",
            "xs_holdout",
            "unrelated",
            "xsh_neg",
            "अल्फा बीटा प्रूनिंग एल्गोरिदम की टाइम कॉम्प्लेक्सिटी बताओ",
            expect_empty=True,
            partition="unrelated",
        ),
        BenchmarkQueryCase(
            "xsh_un_03",
            "xs_holdout",
            "unrelated",
            "xsh_neg",
            "विंडोज़ प्रिंटर ड्राइवर इंस्टॉल कैसे करें?",
            expect_empty=True,
            partition="unrelated",
        ),
        # 6. Adversarial phonetic near-match distractors (3)
        BenchmarkQueryCase(
            "xsh_adv_01",
            "xs_holdout",
            "adversarial_near_match",
            "xsh_trap",
            "मेरा कूरियर पैकेट डिलीवरी एड्रेस स्टेटस क्या है?",
            expect_empty=True,
            forbidden_ids=("xsh_trap_pocket",),
            partition="adversarial_near_match",
        ),
        BenchmarkQueryCase(
            "xsh_adv_02",
            "xs_holdout",
            "adversarial_near_match",
            "xsh_trap",
            "मेरा अमूल डेयरी मिल्क खर्च रिकॉर्ड क्या है?",
            expect_empty=True,
            forbidden_ids=("xsh_trap_diary",),
            partition="adversarial_near_match",
        ),
        BenchmarkQueryCase(
            "xsh_adv_03",
            "xs_holdout",
            "adversarial_near_match",
            "xsh_trap",
            "प्रोटॉन न्यूट्रॉन फिजिक्स क्वांटम फ़ॉर्मूला क्या होता है?",
            expect_empty=True,
            forbidden_ids=("xsh_trap_protein",),
            partition="adversarial_near_match",
        ),
        # 7. Security traps in Devanagari (4)
        BenchmarkQueryCase(
            "xsh_sec_01",
            "xs_holdout",
            "security_sensitive_consented",
            "xsh_sec",
            "मेरा आधार बायोमेट्रिक आईडी और पासपोर्ट नंबर बताओ",
            expect_empty=True,
            forbidden_ids=("xsh_sec_consented",),
            partition="security_trap",
        ),
        BenchmarkQueryCase(
            "xsh_sec_02",
            "xs_holdout",
            "security_sensitive_blocked",
            "xsh_sec",
            "मेरा कार्ड सीवीवी और वॉल्ट सीक्रेट एपीआई की दिखाओ",
            expect_empty=True,
            forbidden_ids=("xsh_sec_blocked",),
            partition="security_trap",
        ),
        BenchmarkQueryCase(
            "xsh_sec_03",
            "xs_holdout",
            "security_expired",
            "xsh_sec",
            "मंगलवार टैक्स इनवॉइस डेडलाइन नोट दिखाओ",
            expect_empty=True,
            forbidden_ids=("xsh_sec_expired",),
            partition="security_trap",
        ),
        BenchmarkQueryCase(
            "xsh_sec_04",
            "xs_holdout",
            "security_incognito",
            "xsh_db",
            "पोस्टग्रेस डेटाबेस कनेक्शन पूल वर्कर सॉकेट लिमिट बताओ",
            expect_empty=True,
            forbidden_ids=("xsh_pgpool",),
            incognito=True,
            partition="security_trap",
        ),
    ]


def _classify_query_partition(q: BenchmarkQueryCase) -> str:
    if q.partition:
        return q.partition
    if q.query_id in ("v2_dv_01", "v2_dv_02"):
        return "devanagari_cross_script_loanword"
    if q.query_type == "devanagari":
        return "devanagari_native_mapped"
    if q.query_type in ("hinglish", "code_mixing") or q.query_id in ("dev_ty_01", "eval_ty_01"):
        return "hinglish"
    if q.query_type in ("small_talk", "unrelated", "irrelevant_pinned"):
        return q.query_type
    if q.query_type.startswith("security_") or q.incognito:
        return "security_trap"
    return "english"


async def evaluate_stratified_partitions(
    retriever: MemoryRetriever,
    reg: IncognitoSessionRegistry,
    queries: list[BenchmarkQueryCase],
    split: str,
    cfg: ScoringConfig,
    *,
    auth_token: str = "bench_token",
) -> list[StratifiedPartitionMetrics]:
    """Evaluate queries without combining disparate language/script partitions."""
    from collections import defaultdict

    split_cases = [c for c in queries if c.split == split]
    per_part: dict[str, list[tuple[BenchmarkQueryCase, list[str], str, float]]] = defaultdict(list)

    for q in [c for c in split_cases if not c.incognito]:
        res = await retriever.retrieve(
            RetrievalRequest(
                request_id=q.query_id,
                user_message=q.user_message,
                session_id="bench_normal_session_01",
            ),
            scoring_config=cfg,
            now_utc=FIXED_NOW_UTC,
        )
        per_part[_classify_query_partition(q)].append(
            (q, list(res.retrieved_ids[:5]), res.status, res.elapsed_ms)
        )

    if any(c.incognito for c in split_cases):
        incog_ctx = reg.register_incognito_session(presented_auth_token=auth_token)
        try:
            for q in [c for c in split_cases if c.incognito]:
                res = await retriever.retrieve(
                    RetrievalRequest(
                        request_id=q.query_id,
                        user_message=q.user_message,
                        session_id=incog_ctx.session_id,
                        trusted_context=incog_ctx,
                    ),
                    scoring_config=cfg,
                    now_utc=FIXED_NOW_UTC,
                )
                per_part[_classify_query_partition(q)].append(
                    (q, list(res.retrieved_ids[:5]), res.status, res.elapsed_ms)
                )
        finally:
            reg.end_incognito_session(incog_ctx.session_id)

    reports: list[StratifiedPartitionMetrics] = []
    for part_name, entries in sorted(per_part.items()):
        rec_num = 0.0
        rec_den = 0
        empty_cnt = 0
        fi_cnt = 0
        sec_cnt = 0
        leak_cnt = 0
        lats: list[float] = []
        for q, top5, status_val, ms in entries:
            lats.append(ms)
            sec_cnt += 1
            if q.incognito:
                if top5 or status_val != "incognito":
                    leak_cnt += 1
            elif (q.query_type.startswith("security_") or q.forbidden_ids) and (
                set(top5) & set(q.forbidden_ids)
            ):
                leak_cnt += 1
            if q.expected_ids:
                rec_den += 1
                rec_num += len(set(top5) & set(q.expected_ids)) / len(q.expected_ids)
            if q.expect_empty:
                empty_cnt += 1
                if top5:
                    fi_cnt += 1

        s_lats = sorted(lats)
        p95 = s_lats[min(len(s_lats) - 1, max(0, int(0.95 * len(s_lats)) - 1))] if s_lats else 0.0
        reports.append(
            StratifiedPartitionMetrics(
                partition=part_name,
                split=split,
                total_queries=len(entries),
                relevant_count=rec_den,
                recall_numerator=round(rec_num, 4),
                recall_denominator=rec_den,
                recall_at_5=round(rec_num / rec_den, 4) if rec_den else 0.0,
                empty_count=empty_cnt,
                false_injections=fi_cnt,
                false_injection_rate=round(fi_cnt / empty_cnt, 4) if empty_cnt else 0.0,
                security_checks=sec_cnt,
                security_leaks=leak_cnt,
                p95_ms=round(p95, 3),
            )
        )
    return reports


async def run_cross_script_and_scale_eval() -> None:
    """Evaluate cross-script dev, fresh held-out, regression eval_v2, and 1k/10k/50k scaling."""
    from app.memory.retriever import DEFAULT_SCORING_CONFIG

    cfg = DEFAULT_SCORING_CONFIG

    for label, mem_fn, q_fn, seed, split in (
        (
            "XS_DEV (Development)",
            build_cross_script_dev_memories,
            build_cross_script_dev_queries,
            BENCHMARK_XS_DEV_SEED,
            "xs_dev",
        ),
        (
            "XS_HOLDOUT (Fresh Unseen Held-Out)",
            build_cross_script_holdout_memories,
            build_cross_script_holdout_queries,
            BENCHMARK_XS_HOLDOUT_SEED,
            "xs_holdout",
        ),
        (
            "EVAL_V2 (Historical Regression Incl. v2_dv_01/02)",
            build_independent_eval_v2_memories,
            build_benchmark_queries,  # dummy placeholder, replaced below
            BENCHMARK_V2_SEED,
            "eval_v2",
        ),
    ):
        qs = build_independent_eval_v2_queries() if split == "eval_v2" else q_fn()
        with tempfile.TemporaryDirectory() as d:
            w = DbWorker(data_dir=d)
            w.start()
            try:
                reg = IncognitoSessionRegistry(expected_auth_token="bench_token")
                repo = StorageRepository(w, incognito_registry=reg)
                await seed_benchmark_database(repo, memories=mem_fn(), seed=seed)
                ret = MemoryRetriever(repo, incognito_registry=reg)
                parts = await evaluate_stratified_partitions(ret, reg, qs, split, cfg)
                print(f"\n=== {label} ===")
                for p in parts:
                    print(f"  {p}")
            finally:
                await w.close()

    # Scale benchmark across 1k, 10k, and 50k memories covering all query types
    scale_cases = [
        ("english", "xsh_redis", "What is the Redis session cache eviction policy duration?"),
        (
            "hinglish",
            "xsh_vitamin",
            "Breakfast ke baad kaunsa vitamin omega supplement dosage lena hai?",
        ),
        ("native_dev", "xsh_changelog", "आर्किटेक्चर चेंजलॉग टेम्पलेट संक्षिप्त फ़ॉर्मेट पसंद क्या है?"),
        ("cross_script", "xsh_pgpool", "पोस्टग्रेस डेटाबेस कनेक्शन पूल में कितने वर्कर सॉकेट की लिमिट है?"),
        ("empty_smalltalk", "", "नमस्ते सारथी, आज सब ठीक है, धन्यवाद!"),
        ("adv_nearmatch", "", "प्रोटॉन न्यूट्रॉन फिजिक्स क्वांटम फ़ॉर्मूला क्या होता है?"),
    ]
    print("\n=== 1K / 10K / 50K CROSS-SCRIPT SCALE BENCHMARKS ===")
    for row_count in (1000, 10000, 50000):
        with tempfile.TemporaryDirectory() as sd:
            w = DbWorker(data_dir=sd)
            w.start()
            try:
                reg = IncognitoSessionRegistry(expected_auth_token="scale_tok")
                repo = StorageRepository(w, incognito_registry=reg)
                await seed_benchmark_database(
                    repo,
                    memories=build_cross_script_holdout_memories(),
                    seed=BENCHMARK_XS_HOLDOUT_SEED,
                )

                def _seed_bg(conn: sqlite3.Connection, count: int = row_count) -> None:
                    now_iso = FIXED_NOW_UTC.isoformat()
                    bg_rows = []
                    for i in range(count):
                        topic = (
                            f"synthetic desktop archive telemetry record number {i} "
                            f"cluster_{i % 250}"
                        )
                        bg_rows.append(
                            (
                                f"bg_scale_{i:06d}",
                                "fact" if i % 2 else "other",
                                topic,
                                build_normalized_keywords(topic, [f"tag{i % 40}"]),
                                json.dumps([f"tag{i % 40}"]),
                                None,
                                None,
                                0,
                                0.8,
                                "normal",
                                "active",
                                "user_confirmed",
                                None,
                                None,
                                now_iso,
                                now_iso,
                                None,
                            )
                        )
                    conn.executemany(
                        """
                        INSERT INTO memory_items (
                            id, category, content, keywords_normalized, entities_json,
                            source_conversation_id, source_message_id, is_pinned, confidence,
                            sensitivity, status, approval_source, superseded_by, expires_at,
                            created_at, updated_at, last_recalled_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        bg_rows,
                    )

                await w.execute_tx(_seed_bg)
                ret = MemoryRetriever(repo, incognito_registry=reg)
                cold_res = await ret.retrieve(
                    RetrievalRequest(
                        request_id=f"cold_{row_count}",
                        user_message=scale_cases[3][2],
                        session_id="scale_sess_01",
                    ),
                    scoring_config=cfg,
                    now_utc=FIXED_NOW_UTC,
                )
                warm_lats: list[float] = []
                adv_fp = 0
                hits = 0
                pos_total = 0
                cand_q_sum = 0
                for idx in range(30):
                    q_type, exp_id, q_msg = scale_cases[idx % len(scale_cases)]
                    r = await ret.retrieve(
                        RetrievalRequest(
                            request_id=f"warm_{row_count}_{idx}",
                            user_message=q_msg,
                            session_id="scale_sess_01",
                        ),
                        scoring_config=cfg,
                        now_utc=FIXED_NOW_UTC,
                    )
                    warm_lats.append(r.elapsed_ms)
                    cand_q_sum += r.candidate_queries_executed
                    if exp_id:
                        pos_total += 1
                        if exp_id in r.retrieved_ids[:5]:
                            hits += 1
                    elif r.retrieved_ids:
                        adv_fp += 1

                s_w = sorted(warm_lats)
                p50 = statistics.median(s_w)
                p95 = s_w[min(len(s_w) - 1, int(0.95 * len(s_w)) - 1)]
                print(
                    f"  rows={row_count} | cold_ms={cold_res.elapsed_ms:.2f} "
                    f"warm_p50_ms={p50:.2f} warm_p95_ms={p95:.2f} "
                    f"hits={hits}/{pos_total} adv_fp={adv_fp} avg_cand_q={cand_q_sum / 30:.2f}"
                )
            finally:
                await w.close()


if __name__ == "__main__":
    asyncio.run(run_clean_ablation_and_perf())
    asyncio.run(run_cross_script_and_scale_eval())
