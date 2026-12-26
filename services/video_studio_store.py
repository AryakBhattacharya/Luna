"""Persistent SQLite + filesystem storage for Luna Video Studio projects and scenes."""

from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import uuid

from utils.logger import get_logger
from utils.paths import app_data_path

_log = get_logger("video_studio_store")


def resolve_studio_db_path(db_path: str | None = None) -> str:
    """Resolve studio/media DB path to a writable user-data location (never CWD-relative)."""
    raw = (db_path or "").strip()
    if raw == ":memory:":
        return raw
    if not raw:
        return str(app_data_path("core/state/video_studio.db"))
    p = Path(raw)
    if p.is_absolute():
        return str(p)
    return str(app_data_path(p))


DEFAULT_STUDIO_DB = str(app_data_path("core/state/video_studio.db"))
DEFAULT_PROJECTS_ROOT = (
    r"F:\Luna Models\Luna Projects"
    if os.path.exists(r"F:\Luna Models")
    else str(Path.home() / "Videos" / "Luna Projects")
)

ASPECT_TO_RESOLUTION = {
    "16:9": ("16:9 480p (832×480)", 832, 480),
    "9:16": ("9:16 480p (480×832)", 480, 832),
    "1:1": ("1:1 Square (512×512)", 512, 512),
}


def _now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _safe_dir_name(name: str) -> str:
    cleaned = re.sub(r'[<>:"/\\|?*]+', "_", (name or "Untitled Project").strip())
    return cleaned[:64] or "Untitled Project"


@dataclass
class VideoProject:
    id: str
    name: str
    description: str = ""
    thumbnail_path: str = ""
    video_title: str = ""
    video_description: str = ""
    aspect_ratio: str = "16:9"
    target_duration: float = 30.0
    fps: int = 16
    visual_style: str = ""
    visual_style_preset: str = "Cinematic 3D Animation"
    visual_bible: dict = field(default_factory=dict)
    global_negative_prompt: str = ""
    default_pipeline: str = "wan"
    default_model: str = ""
    default_steps: int = 20
    default_cfg: float = 5.0
    timeline_mode: str = "automatic"  # "narration_first" | "visual_first" | "automatic"
    transition_type: str = "crossfade"
    transition_duration: float = 0.5
    default_voice_config: dict = field(default_factory=dict)
    audio_config: dict = field(default_factory=dict)
    final_video_path: str = ""
    project_dir: str = ""
    created_at: str = ""
    updated_at: str = ""


@dataclass
class VideoScene:
    id: str
    project_id: str
    scene_number: int
    title: str = "New Scene"
    description: str = ""
    prompt: str = ""
    negative_prompt: str = ""
    start_time: float = 0.0
    end_time: float = 3.0
    duration: float = 3.0
    pipeline_type: str = "wan"
    model_name: str = ""
    resolution: str = "16:9 480p (832×480)"
    width: int = 832
    height: int = 480
    frame_count: int = 49
    fps: int = 16
    steps: int = 20
    cfg: float = 5.0
    seed: int = -1
    reference_image_path: str = ""
    generated_video_path: str = ""
    status: str = "pending"
    locked: bool = False
    voiceover_text: str = ""
    narration_audio_path: str = ""
    narration_duration: float = 0.0
    narration_enabled: bool = True
    narration_engine: str = "xtts_v2"
    narration_voice_id: str = ""
    narration_speed: float = 1.0
    camera_movement: str = "Auto / Smooth Cinematic"
    character_tags: str = ""
    inherit_negative_prompt: bool = True
    audio_offset: float = 0.0
    trim_start: float = 0.0
    trim_end: float = 0.0
    importance: float = 1.0
    audio_effects: list = field(default_factory=list)
    updated_at: str = ""


@dataclass
class VoiceProfile:
    id: str
    name: str
    engine: str = "xtts_v2"
    voice_id: str = ""
    sample_path: str = ""
    language: str = "en"
    accent: str = ""
    gender: str = ""
    description: str = ""
    authorized: bool = True
    created_at: str = ""


@dataclass
class AudioAsset:
    id: str
    name: str
    category: str = "sfx"  # "music" | "sfx" | "ambient"
    file_path: str = ""
    duration: float = 0.0
    created_at: str = ""


class VideoStudioStore:
    """SQLite-backed store for Video Studio projects, scenes, and organized asset folders."""

    def __init__(self, db_path: str = DEFAULT_STUDIO_DB, projects_root: str = DEFAULT_PROJECTS_ROOT):
        self.db_path = resolve_studio_db_path(db_path)
        self.projects_root = projects_root
        if self.db_path != ":memory:":
            db_dir = os.path.dirname(self.db_path)
            _log.info("Initializing VideoStudioStore DB directory: %s", db_dir)
            os.makedirs(db_dir, exist_ok=True)
        os.makedirs(self.projects_root, exist_ok=True)
        self._init_db()

    @contextmanager
    def _connect(self):
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def _init_db(self):
        with self._connect() as conn:
            conn.execute("PRAGMA journal_mode = WAL")
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS projects (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    description TEXT DEFAULT '',
                    thumbnail_path TEXT DEFAULT '',
                    video_title TEXT DEFAULT '',
                    video_description TEXT DEFAULT '',
                    aspect_ratio TEXT DEFAULT '16:9',
                    target_duration REAL DEFAULT 30.0,
                    fps INTEGER DEFAULT 16,
                    visual_style TEXT DEFAULT '',
                    visual_style_preset TEXT DEFAULT 'Cinematic 3D Animation',
                    visual_bible_json TEXT DEFAULT '{}',
                    global_negative_prompt TEXT DEFAULT '',
                    default_pipeline TEXT DEFAULT 'wan',
                    default_model TEXT DEFAULT '',
                    default_steps INTEGER DEFAULT 20,
                    default_cfg REAL DEFAULT 5.0,
                    timeline_mode TEXT DEFAULT 'automatic',
                    transition_type TEXT DEFAULT 'crossfade',
                    transition_duration REAL DEFAULT 0.5,
                    default_voice_json TEXT DEFAULT '{}',
                    audio_config_json TEXT DEFAULT '{}',
                    final_video_path TEXT DEFAULT '',
                    project_dir TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS scenes (
                    id TEXT PRIMARY KEY,
                    project_id TEXT NOT NULL,
                    scene_number INTEGER NOT NULL,
                    title TEXT DEFAULT '',
                    description TEXT DEFAULT '',
                    prompt TEXT DEFAULT '',
                    negative_prompt TEXT DEFAULT '',
                    start_time REAL DEFAULT 0.0,
                    end_time REAL DEFAULT 3.0,
                    duration REAL DEFAULT 3.0,
                    pipeline_type TEXT DEFAULT 'wan',
                    model_name TEXT DEFAULT '',
                    resolution TEXT DEFAULT '16:9 480p (832×480)',
                    width INTEGER DEFAULT 832,
                    height INTEGER DEFAULT 480,
                    frame_count INTEGER DEFAULT 49,
                    fps INTEGER DEFAULT 16,
                    steps INTEGER DEFAULT 20,
                    cfg REAL DEFAULT 5.0,
                    seed INTEGER DEFAULT -1,
                    reference_image_path TEXT DEFAULT '',
                    generated_video_path TEXT DEFAULT '',
                    status TEXT DEFAULT 'pending',
                    locked INTEGER DEFAULT 0,
                    voiceover_text TEXT DEFAULT '',
                    narration_audio_path TEXT DEFAULT '',
                    narration_duration REAL DEFAULT 0.0,
                    narration_enabled INTEGER DEFAULT 1,
                    narration_engine TEXT DEFAULT 'xtts_v2',
                    narration_voice_id TEXT DEFAULT '',
                    narration_speed REAL DEFAULT 1.0,
                    camera_movement TEXT DEFAULT 'Auto / Smooth Cinematic',
                    character_tags TEXT DEFAULT '',
                    inherit_negative_prompt INTEGER DEFAULT 1,
                    audio_offset REAL DEFAULT 0.0,
                    trim_start REAL DEFAULT 0.0,
                    trim_end REAL DEFAULT 0.0,
                    importance REAL DEFAULT 1.0,
                    audio_effects_json TEXT DEFAULT '[]',
                    updated_at TEXT NOT NULL,
                    FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS voice_profiles (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    engine TEXT NOT NULL,
                    voice_id TEXT DEFAULT '',
                    sample_path TEXT DEFAULT '',
                    language TEXT DEFAULT 'en',
                    accent TEXT DEFAULT '',
                    gender TEXT DEFAULT '',
                    description TEXT DEFAULT '',
                    authorized INTEGER DEFAULT 1,
                    created_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS audio_assets (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    category TEXT NOT NULL,
                    file_path TEXT NOT NULL,
                    duration REAL DEFAULT 0.0,
                    created_at TEXT NOT NULL
                )
                """
            )
            existing_proj_cols = {
                r["name"] for r in conn.execute("PRAGMA table_info(projects)").fetchall()
            }
            proj_migrations = {
                "visual_style_preset": "TEXT DEFAULT 'Cinematic 3D Animation'",
                "visual_bible_json": "TEXT DEFAULT '{}'",
                "timeline_mode": "TEXT DEFAULT 'automatic'",
                "transition_type": "TEXT DEFAULT 'crossfade'",
                "transition_duration": "REAL DEFAULT 0.5",
                "default_voice_json": "TEXT DEFAULT '{}'",
            }
            for col, col_def in proj_migrations.items():
                if col not in existing_proj_cols:
                    conn.execute(f"ALTER TABLE projects ADD COLUMN {col} {col_def}")

            existing_cols = {
                r["name"] for r in conn.execute("PRAGMA table_info(scenes)").fetchall()
            }
            migrations = {
                "narration_audio_path": "TEXT DEFAULT ''",
                "narration_duration": "REAL DEFAULT 0.0",
                "narration_enabled": "INTEGER DEFAULT 1",
                "narration_engine": "TEXT DEFAULT 'xtts_v2'",
                "narration_voice_id": "TEXT DEFAULT ''",
                "narration_speed": "REAL DEFAULT 1.0",
                "camera_movement": "TEXT DEFAULT 'Auto / Smooth Cinematic'",
                "character_tags": "TEXT DEFAULT ''",
                "inherit_negative_prompt": "INTEGER DEFAULT 1",
                "audio_offset": "REAL DEFAULT 0.0",
                "trim_start": "REAL DEFAULT 0.0",
                "trim_end": "REAL DEFAULT 0.0",
                "importance": "REAL DEFAULT 1.0",
            }
            for col, col_def in migrations.items():
                if col not in existing_cols:
                    conn.execute(f"ALTER TABLE scenes ADD COLUMN {col} {col_def}")
        self._seed_default_voices()

    def _seed_default_voices(self):
        if self.list_voice_profiles():
            return
        defaults = [
            ("Starling (Luna Clone)", "xtts_v2", "", os.path.join("audio", "voices", "Starling.wav"), "en", "US", "Female", "Built-in Luna voice sample"),
            ("Maddie (Luna Clone)", "xtts_v2", "", os.path.join("audio", "voices", "Maddie.wav"), "en", "US", "Female", "Built-in Maddie voice sample"),
            ("Kokoro Heart (US Female)", "kokoro", "af_heart", "", "en", "US", "Female", "Natural warm Kokoro voice"),
            ("Kokoro Fenrir (US Male)", "kokoro", "am_fenrir", "", "en", "US", "Male", "Deep cinematic Kokoro voice"),
            ("Edge Jenny (US Female)", "edge_tts", "en-US-JennyNeural", "", "en", "US", "Female", "Neural cloud fallback voice"),
        ]
        for name, engine, vid, sample, lang, accent, gender, desc in defaults:
            if sample and not os.path.exists(sample):
                continue
            self.add_voice_profile(
                name=name,
                engine=engine,
                voice_id=vid,
                sample_path=sample,
                language=lang,
                accent=accent,
                gender=gender,
                description=desc,
                authorized=True,
            )

    def _ensure_project_dirs(self, project_dir: str):
        base = Path(project_dir)
        (base / "scenes").mkdir(parents=True, exist_ok=True)
        (base / "audio" / "sound_effects").mkdir(parents=True, exist_ok=True)
        (base / "exports").mkdir(parents=True, exist_ok=True)

    def _unique_project_dir(self, name: str) -> str:
        safe = _safe_dir_name(name)
        candidate = Path(self.projects_root) / safe
        if not candidate.exists():
            return str(candidate)
        idx = 2
        while (Path(self.projects_root) / f"{safe}_{idx}").exists():
            idx += 1
        return str(Path(self.projects_root) / f"{safe}_{idx}")

    def scene_dir(self, project: VideoProject, scene_number: int) -> Path:
        sdir = Path(project.project_dir) / "scenes" / f"scene_{scene_number:03d}"
        sdir.mkdir(parents=True, exist_ok=True)
        return sdir

    def _sync_project_json(self, project: VideoProject):
        try:
            self._ensure_project_dirs(project.project_dir)
            payload = {
                "id": project.id,
                "name": project.name,
                "description": project.description,
                "video_title": project.video_title,
                "aspect_ratio": project.aspect_ratio,
                "target_duration": project.target_duration,
                "fps": project.fps,
                "visual_style": project.visual_style,
                "global_negative_prompt": project.global_negative_prompt,
                "default_pipeline": project.default_pipeline,
                "default_model": project.default_model,
                "created_at": project.created_at,
                "updated_at": project.updated_at,
            }
            (Path(project.project_dir) / "project.json").write_text(
                json.dumps(payload, indent=2), encoding="utf-8"
            )
        except Exception:
            pass

    def _row_to_project(self, row: sqlite3.Row) -> VideoProject:
        return VideoProject(
            id=row["id"],
            name=row["name"],
            description=row["description"] or "",
            thumbnail_path=row["thumbnail_path"] or "",
            video_title=row["video_title"] or "",
            video_description=row["video_description"] or "",
            aspect_ratio=row["aspect_ratio"] or "16:9",
            target_duration=float(row["target_duration"] or 30.0),
            fps=int(row["fps"] or 16),
            visual_style=row["visual_style"] or "",
            visual_style_preset=row["visual_style_preset"] or "Cinematic 3D Animation",
            visual_bible=json.loads(row["visual_bible_json"] or "{}"),
            global_negative_prompt=row["global_negative_prompt"] or "",
            default_pipeline=row["default_pipeline"] or "wan",
            default_model=row["default_model"] or "",
            default_steps=int(row["default_steps"] or 20),
            default_cfg=float(row["default_cfg"] or 5.0),
            timeline_mode=row["timeline_mode"] or "automatic",
            transition_type=row["transition_type"] or "crossfade",
            transition_duration=float(row["transition_duration"] if row["transition_duration"] is not None else 0.5),
            default_voice_config=json.loads(row["default_voice_json"] or "{}"),
            audio_config=json.loads(row["audio_config_json"] or "{}"),
            final_video_path=row["final_video_path"] or "",
            project_dir=row["project_dir"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )

    def _row_to_scene(self, row: sqlite3.Row) -> VideoScene:
        return VideoScene(
            id=row["id"],
            project_id=row["project_id"],
            scene_number=int(row["scene_number"]),
            title=row["title"] or f"Scene {row['scene_number']}",
            description=row["description"] or "",
            prompt=row["prompt"] or "",
            negative_prompt=row["negative_prompt"] or "",
            start_time=float(row["start_time"] or 0.0),
            end_time=float(row["end_time"] or 3.0),
            duration=float(row["duration"] or 3.0),
            pipeline_type=row["pipeline_type"] or "wan",
            model_name=row["model_name"] or "",
            resolution=row["resolution"] or "16:9 480p (832×480)",
            width=int(row["width"] or 832),
            height=int(row["height"] or 480),
            frame_count=int(row["frame_count"] or 49),
            fps=int(row["fps"] or 16),
            steps=int(row["steps"] or 20),
            cfg=float(row["cfg"] or 5.0),
            seed=int(row["seed"] if row["seed"] is not None else -1),
            reference_image_path=row["reference_image_path"] or "",
            generated_video_path=row["generated_video_path"] or "",
            status=row["status"] or "pending",
            locked=bool(row["locked"]),
            voiceover_text=row["voiceover_text"] or "",
            narration_audio_path=row["narration_audio_path"] or "",
            narration_duration=float(row["narration_duration"] or 0.0),
            narration_enabled=bool(row["narration_enabled"] if row["narration_enabled"] is not None else 1),
            narration_engine=row["narration_engine"] or "xtts_v2",
            narration_voice_id=row["narration_voice_id"] or "",
            narration_speed=float(row["narration_speed"] or 1.0),
            camera_movement=row["camera_movement"] or "Auto / Smooth Cinematic",
            character_tags=row["character_tags"] or "",
            inherit_negative_prompt=bool(
                row["inherit_negative_prompt"] if row["inherit_negative_prompt"] is not None else 1
            ),
            audio_offset=float(row["audio_offset"] or 0.0),
            trim_start=float(row["trim_start"] or 0.0),
            trim_end=float(row["trim_end"] or 0.0),
            importance=float(row["importance"] or 1.0),
            audio_effects=json.loads(row["audio_effects_json"] or "[]"),
            updated_at=row["updated_at"],
        )

    def _row_to_voice_profile(self, row: sqlite3.Row) -> VoiceProfile:
        return VoiceProfile(
            id=row["id"],
            name=row["name"],
            engine=row["engine"],
            voice_id=row["voice_id"] or "",
            sample_path=row["sample_path"] or "",
            language=row["language"] or "en",
            accent=row["accent"] or "",
            gender=row["gender"] or "",
            description=row["description"] or "",
            authorized=bool(row["authorized"]),
            created_at=row["created_at"],
        )

    def _row_to_audio_asset(self, row: sqlite3.Row) -> AudioAsset:
        return AudioAsset(
            id=row["id"],
            name=row["name"],
            category=row["category"] or "sfx",
            file_path=row["file_path"],
            duration=float(row["duration"] or 0.0),
            created_at=row["created_at"],
        )

    # ------------------------------------------------------------------
    # Project CRUD
    # ------------------------------------------------------------------
    def create_project(
        self,
        name: str,
        description: str = "",
        aspect_ratio: str = "16:9",
        target_duration: float = 30.0,
        fps: int = 16,
        visual_style: str = "",
        visual_style_preset: str = "Cinematic 3D Animation",
        visual_bible: dict | None = None,
        global_negative_prompt: str = "",
        default_pipeline: str = "wan",
        default_model: str = "",
        timeline_mode: str = "automatic",
    ) -> VideoProject:
        pid = uuid.uuid4().hex[:12]
        now = _now_iso()
        pdir = self._unique_project_dir(name)
        self._ensure_project_dirs(pdir)

        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO projects (
                    id, name, description, video_title, aspect_ratio, target_duration,
                    fps, visual_style, visual_style_preset, visual_bible_json,
                    global_negative_prompt, default_pipeline, default_model,
                    timeline_mode, project_dir, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    pid,
                    name.strip() or "Untitled Project",
                    description,
                    name.strip() or "Untitled Project",
                    aspect_ratio,
                    target_duration,
                    fps,
                    visual_style,
                    visual_style_preset,
                    json.dumps(visual_bible or {}),
                    global_negative_prompt,
                    default_pipeline,
                    default_model,
                    timeline_mode,
                    pdir,
                    now,
                    now,
                ),
            )
        proj = self.get_project(pid)
        self._sync_project_json(proj)
        return proj

    def list_projects(self) -> list[VideoProject]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM projects ORDER BY updated_at DESC").fetchall()
        return [self._row_to_project(r) for r in rows]

    def get_project(self, project_id: str) -> VideoProject | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
        return self._row_to_project(row) if row else None

    def update_project(self, project_id: str, **fields) -> VideoProject | None:
        allowed = {
            "name", "description", "thumbnail_path", "video_title", "video_description",
            "aspect_ratio", "target_duration", "fps", "visual_style", "visual_style_preset",
            "global_negative_prompt", "default_pipeline", "default_model", "default_steps",
            "default_cfg", "timeline_mode", "transition_type", "transition_duration",
            "final_video_path",
        }
        updates = {k: v for k, v in fields.items() if k in allowed}
        if "audio_config" in fields:
            updates["audio_config_json"] = json.dumps(fields["audio_config"])
        if "visual_bible" in fields:
            updates["visual_bible_json"] = json.dumps(fields["visual_bible"])
        if "default_voice_config" in fields:
            updates["default_voice_json"] = json.dumps(fields["default_voice_config"])
        if not updates:
            return self.get_project(project_id)

        updates["updated_at"] = _now_iso()
        cols = ", ".join(f"{k} = ?" for k in updates)
        vals = list(updates.values()) + [project_id]
        with self._connect() as conn:
            conn.execute(f"UPDATE projects SET {cols} WHERE id = ?", vals)
        proj = self.get_project(project_id)
        if proj:
            self._sync_project_json(proj)
        return proj

    def rename_project(self, project_id: str, new_name: str) -> VideoProject | None:
        return self.update_project(project_id, name=new_name.strip() or "Untitled Project")

    def duplicate_project(self, project_id: str) -> VideoProject | None:
        src = self.get_project(project_id)
        if not src:
            return None
        copy = self.create_project(
            name=f"{src.name} (Copy)",
            description=src.description,
            aspect_ratio=src.aspect_ratio,
            target_duration=src.target_duration,
            fps=src.fps,
            visual_style=src.visual_style,
            global_negative_prompt=src.global_negative_prompt,
            default_pipeline=src.default_pipeline,
            default_model=src.default_model,
        )
        for s in self.list_scenes(src.id):
            self.add_scene(
                copy.id,
                title=s.title,
                description=s.description,
                prompt=s.prompt,
                negative_prompt=s.negative_prompt,
                pipeline_type=s.pipeline_type,
                model_name=s.model_name,
                resolution=s.resolution,
                width=s.width,
                height=s.height,
                frame_count=s.frame_count,
                fps=s.fps,
                steps=s.steps,
                cfg=s.cfg,
                seed=s.seed,
                voiceover_text=s.voiceover_text,
            )
        return copy

    def delete_project(self, project_id: str, delete_files: bool = False):
        proj = self.get_project(project_id)
        with self._connect() as conn:
            conn.execute("DELETE FROM projects WHERE id = ?", (project_id,))
        if delete_files and proj and proj.project_dir and os.path.exists(proj.project_dir):
            shutil.rmtree(proj.project_dir, ignore_errors=True)

    # ------------------------------------------------------------------
    # Scene CRUD & Timeline Reordering
    # ------------------------------------------------------------------
    def list_scenes(self, project_id: str) -> list[VideoScene]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM scenes WHERE project_id = ? ORDER BY scene_number ASC",
                (project_id,),
            ).fetchall()
        return [self._row_to_scene(r) for r in rows]

    def get_scene(self, scene_id: str) -> VideoScene | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM scenes WHERE id = ?", (scene_id,)).fetchone()
        return self._row_to_scene(row) if row else None

    def add_scene(self, project_id: str, **kwargs) -> VideoScene:
        proj = self.get_project(project_id)
        if not proj:
            raise ValueError(f"Project {project_id} not found")

        existing = self.list_scenes(project_id)
        num = len(existing) + 1
        start_t = existing[-1].end_time if existing else 0.0
        res_label, w, h = ASPECT_TO_RESOLUTION.get(proj.aspect_ratio, ASPECT_TO_RESOLUTION["16:9"])

        fps = int(kwargs.get("fps", proj.fps or 16))
        frames = int(kwargs.get("frame_count", 49))
        duration = float(kwargs.get("duration", round(frames / max(fps, 1), 2)))
        end_t = round(start_t + duration, 2)

        sid = uuid.uuid4().hex[:12]
        now = _now_iso()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO scenes (
                    id, project_id, scene_number, title, description, prompt, negative_prompt,
                    start_time, end_time, duration, pipeline_type, model_name, resolution,
                    width, height, frame_count, fps, steps, cfg, seed, reference_image_path,
                    generated_video_path, status, locked, voiceover_text, audio_effects_json, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    sid,
                    project_id,
                    num,
                    kwargs.get("title") or f"Scene {num}",
                    kwargs.get("description", ""),
                    kwargs.get("prompt", ""),
                    kwargs.get("negative_prompt", proj.global_negative_prompt),
                    round(start_t, 2),
                    end_t,
                    duration,
                    kwargs.get("pipeline_type", proj.default_pipeline),
                    kwargs.get("model_name", proj.default_model),
                    kwargs.get("resolution", res_label),
                    int(kwargs.get("width", w)),
                    int(kwargs.get("height", h)),
                    frames,
                    fps,
                    int(kwargs.get("steps", proj.default_steps)),
                    float(kwargs.get("cfg", proj.default_cfg)),
                    int(kwargs.get("seed", -1)),
                    kwargs.get("reference_image_path", ""),
                    kwargs.get("generated_video_path", ""),
                    kwargs.get("status", "pending"),
                    1 if kwargs.get("locked") else 0,
                    kwargs.get("voiceover_text", ""),
                    json.dumps(kwargs.get("audio_effects", [])),
                    now,
                ),
            )
            conn.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (now, project_id))
        scene = self.get_scene(sid)
        self._write_scene_prompt_json(proj, scene)
        return scene

    def _write_scene_prompt_json(self, project: VideoProject, scene: VideoScene):
        try:
            sdir = self.scene_dir(project, scene.scene_number)
            (sdir / "prompt.json").write_text(
                json.dumps(
                    {
                        "scene_number": scene.scene_number,
                        "title": scene.title,
                        "prompt": scene.prompt,
                        "negative_prompt": scene.negative_prompt,
                        "voiceover_text": scene.voiceover_text,
                        "pipeline_type": scene.pipeline_type,
                        "model_name": scene.model_name,
                        "width": scene.width,
                        "height": scene.height,
                        "frame_count": scene.frame_count,
                        "fps": scene.fps,
                        "steps": scene.steps,
                        "cfg": scene.cfg,
                        "seed": scene.seed,
                    },
                    indent=2,
                ),
                encoding="utf-8",
            )
        except Exception:
            pass

    def update_scene(self, scene_id: str, **fields) -> VideoScene | None:
        allowed = {
            "title", "description", "prompt", "negative_prompt", "start_time", "end_time",
            "duration", "pipeline_type", "model_name", "resolution", "width", "height",
            "frame_count", "fps", "steps", "cfg", "seed", "reference_image_path",
            "generated_video_path", "status", "voiceover_text",
            "narration_audio_path", "narration_duration", "narration_engine",
            "narration_voice_id", "narration_speed",
            "camera_movement", "character_tags", "audio_offset",
            "trim_start", "trim_end", "importance",
        }
        updates = {k: v for k, v in fields.items() if k in allowed}
        if "locked" in fields:
            updates["locked"] = 1 if fields["locked"] else 0
        if "narration_enabled" in fields:
            updates["narration_enabled"] = 1 if fields["narration_enabled"] else 0
        if "inherit_negative_prompt" in fields:
            updates["inherit_negative_prompt"] = 1 if fields["inherit_negative_prompt"] else 0
        if "audio_effects" in fields:
            updates["audio_effects_json"] = json.dumps(fields["audio_effects"])

        scene = self.get_scene(scene_id)
        if not scene or not updates:
            return scene

        # Keep duration in sync when frame_count or fps changes
        if ("frame_count" in updates or "fps" in updates) and "duration" not in updates:
            fc = int(updates.get("frame_count", scene.frame_count))
            fps = max(1, int(updates.get("fps", scene.fps)))
            updates["duration"] = round(fc / fps, 2)

        now = _now_iso()
        updates["updated_at"] = now
        cols = ", ".join(f"{k} = ?" for k in updates)
        vals = list(updates.values()) + [scene_id]
        with self._connect() as conn:
            conn.execute(f"UPDATE scenes SET {cols} WHERE id = ?", vals)
            conn.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (now, scene.project_id))

        if "duration" in updates:
            self.recalculate_timeline(scene.project_id)

        updated = self.get_scene(scene_id)
        proj = self.get_project(scene.project_id)
        if proj and updated:
            self._write_scene_prompt_json(proj, updated)
        return updated

    def delete_scene(self, scene_id: str):
        scene = self.get_scene(scene_id)
        if not scene:
            return
        with self._connect() as conn:
            conn.execute("DELETE FROM scenes WHERE id = ?", (scene_id,))
        self.recalculate_timeline(scene.project_id)

    def duplicate_scene(self, scene_id: str) -> VideoScene | None:
        src = self.get_scene(scene_id)
        if not src:
            return None
        return self.add_scene(
            src.project_id,
            title=f"{src.title} (Copy)",
            description=src.description,
            prompt=src.prompt,
            negative_prompt=src.negative_prompt,
            duration=src.duration,
            pipeline_type=src.pipeline_type,
            model_name=src.model_name,
            resolution=src.resolution,
            width=src.width,
            height=src.height,
            frame_count=src.frame_count,
            fps=src.fps,
            steps=src.steps,
            cfg=src.cfg,
            seed=src.seed,
            reference_image_path=src.reference_image_path,
            voiceover_text=src.voiceover_text,
        )

    def reorder_scenes(self, project_id: str, ordered_scene_ids: list[str]):
        now = _now_iso()
        with self._connect() as conn:
            for idx, sid in enumerate(ordered_scene_ids, start=1):
                conn.execute(
                    "UPDATE scenes SET scene_number = ?, updated_at = ? WHERE id = ? AND project_id = ?",
                    (idx, now, sid, project_id),
                )
        self.recalculate_timeline(project_id)

    def recalculate_timeline(self, project_id: str):
        scenes = self.list_scenes(project_id)
        cursor = 0.0
        now = _now_iso()
        with self._connect() as conn:
            for idx, s in enumerate(scenes, start=1):
                dur = max(0.5, float(s.duration or round(s.frame_count / max(s.fps, 1), 2)))
                end_t = round(cursor + dur, 2)
                conn.execute(
                    """
                    UPDATE scenes
                    SET scene_number = ?, start_time = ?, end_time = ?, duration = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (idx, round(cursor, 2), end_t, dur, now, s.id),
                )
                cursor = end_t
            conn.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (now, project_id))

    def import_script_to_scenes(self, project_id: str, script_text: str) -> list[VideoScene]:
        """Split a multi-line or paragraph script into sequential scenes."""
        lines = [ln.strip() for ln in (script_text or "").splitlines() if ln.strip()]
        if not lines:
            return []
        created = []
        for idx, line in enumerate(lines, start=1):
            created.append(
                self.add_scene(
                    project_id,
                    title=f"Scene {len(self.list_scenes(project_id)) + 1}",
                    prompt=line,
                    voiceover_text=line,
                )
            )
        return created

    # ------------------------------------------------------------------
    # Voice Profiles
    # ------------------------------------------------------------------
    def list_voice_profiles(self, engine: str | None = None) -> list[VoiceProfile]:
        with self._connect() as conn:
            if engine:
                rows = conn.execute(
                    "SELECT * FROM voice_profiles WHERE engine = ? ORDER BY created_at ASC",
                    (engine,),
                ).fetchall()
            else:
                rows = conn.execute("SELECT * FROM voice_profiles ORDER BY created_at ASC").fetchall()
        return [self._row_to_voice_profile(r) for r in rows]

    def get_voice_profile(self, profile_id: str) -> VoiceProfile | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM voice_profiles WHERE id = ?", (profile_id,)).fetchone()
        return self._row_to_voice_profile(row) if row else None

    def add_voice_profile(
        self,
        name: str,
        engine: str = "xtts_v2",
        voice_id: str = "",
        sample_path: str = "",
        language: str = "en",
        accent: str = "",
        gender: str = "",
        description: str = "",
        authorized: bool = True,
    ) -> VoiceProfile:
        vid = uuid.uuid4().hex[:12]
        now = _now_iso()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO voice_profiles (
                    id, name, engine, voice_id, sample_path, language,
                    accent, gender, description, authorized, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    vid,
                    name.strip() or "Custom Voice",
                    engine,
                    voice_id,
                    sample_path,
                    language,
                    accent,
                    gender,
                    description,
                    1 if authorized else 0,
                    now,
                ),
            )
        return self.get_voice_profile(vid)

    def delete_voice_profile(self, profile_id: str):
        with self._connect() as conn:
            conn.execute("DELETE FROM voice_profiles WHERE id = ?", (profile_id,))

    # ------------------------------------------------------------------
    # Reusable Audio Library (Music & Sound Effects)
    # ------------------------------------------------------------------
    def list_audio_assets(self, category: str | None = None) -> list[AudioAsset]:
        with self._connect() as conn:
            if category:
                rows = conn.execute(
                    "SELECT * FROM audio_assets WHERE category = ? ORDER BY created_at DESC",
                    (category,),
                ).fetchall()
            else:
                rows = conn.execute("SELECT * FROM audio_assets ORDER BY created_at DESC").fetchall()
        return [self._row_to_audio_asset(r) for r in rows]

    def add_audio_asset(self, name: str, category: str, file_path: str, duration: float = 0.0) -> AudioAsset:
        aid = uuid.uuid4().hex[:12]
        now = _now_iso()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO audio_assets (id, name, category, file_path, duration, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (aid, name.strip() or os.path.basename(file_path), category, file_path, duration, now),
            )
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM audio_assets WHERE id = ?", (aid,)).fetchone()
        return self._row_to_audio_asset(row)

    def delete_audio_asset(self, asset_id: str):
        with self._connect() as conn:
            conn.execute("DELETE FROM audio_assets WHERE id = ?", (asset_id,))
