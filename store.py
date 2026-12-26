"""Everything the app remembers: courses, sessions, reports and the weekly plan (SQLite)."""

import shutil
import sqlite3
import time
import uuid
from datetime import date, datetime, timedelta
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS courses (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('pdf', 'link')),
    file TEXT NOT NULL DEFAULT '',      -- PDF file name inside data/materials
    url TEXT NOT NULL DEFAULT '',       -- the original link
    page_count INTEGER NOT NULL DEFAULT 0, -- of a PDF; for a YouTube playlist, its videos
    -- Where to continue: always the end of the newest session that isn't deleted.
    page INTEGER NOT NULL DEFAULT 1,    -- in a PDF, or the number of the video
    last_url TEXT NOT NULL DEFAULT '',  -- on a website
    scroll REAL NOT NULL DEFAULT 0,
    created_at REAL NOT NULL,
    deleted_at REAL,                    -- set while in Recently deleted
    colour TEXT NOT NULL DEFAULT '',    -- how it looks; an empty colour or letter is chosen by the app
    letter TEXT NOT NULL DEFAULT '',
    shape TEXT NOT NULL DEFAULT 'book'
);
CREATE TABLE IF NOT EXISTS sessions (
    id INTEGER PRIMARY KEY,
    course_id INTEGER NOT NULL REFERENCES courses(id) ON DELETE CASCADE,
    started_at REAL NOT NULL,
    last_seen REAL NOT NULL,            -- refreshed every few seconds while studying
    ended_at REAL,
    start_page INTEGER NOT NULL DEFAULT 0,
    end_page INTEGER NOT NULL DEFAULT 0,
    end_place TEXT NOT NULL DEFAULT '', -- page title, for links
    end_url TEXT NOT NULL DEFAULT '',
    end_scroll REAL NOT NULL DEFAULT 0,
    title TEXT NOT NULL DEFAULT '',
    report TEXT NOT NULL DEFAULT '',
    submitted INTEGER NOT NULL DEFAULT 0,
    deleted_at REAL
);
CREATE TABLE IF NOT EXISTS slots (      -- the weekly plan: one row per study time
    id INTEGER PRIMARY KEY,
    course_id INTEGER NOT NULL REFERENCES courses(id) ON DELETE CASCADE,
    weekday INTEGER NOT NULL,           -- 0 is Monday
    start INTEGER NOT NULL,             -- minutes after midnight
    minutes INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS videos (     -- what is in a YouTube playlist
    course_id INTEGER NOT NULL REFERENCES courses(id) ON DELETE CASCADE,
    video TEXT NOT NULL,                -- YouTube's id for it
    number INTEGER NOT NULL,            -- 1 is the first
    title TEXT NOT NULL DEFAULT '',     -- empty until it is known
    seconds REAL NOT NULL DEFAULT 0,    -- where you stopped in it
    PRIMARY KEY (course_id, video)
);
CREATE TABLE IF NOT EXISTS settings (name TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS sessions_course ON sessions(course_id, started_at);
"""


class Store:
    def __init__(self, folder):
        self.folder = Path(folder)
        self.materials = self.folder / "materials"
        self.materials.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(self.folder / "study.db", isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA foreign_keys = ON")
        self.db.executescript(SCHEMA)
        # Columns that data from older versions doesn't have yet.
        self._add_column("sessions", "title", "TEXT NOT NULL DEFAULT ''")
        self._add_column("sessions", "deleted_at", "REAL")
        self._add_column("courses", "deleted_at", "REAL")
        self._add_column("courses", "colour", "TEXT NOT NULL DEFAULT ''")
        self._add_column("courses", "letter", "TEXT NOT NULL DEFAULT ''")
        self._add_column("courses", "shape", "TEXT NOT NULL DEFAULT 'book'")
        with self.db:
            self.db.execute("BEGIN")
            self._add_column("sessions", "end_scroll", "REAL NOT NULL DEFAULT 0")
            if self._add_column("sessions", "end_url", "TEXT NOT NULL DEFAULT ''"):
                # Older versions kept the exact place only once per course: that of its newest session, deleted or not.
                self.db.execute(
                    """UPDATE sessions SET (end_url, end_scroll) =
                           (SELECT last_url, scroll FROM courses WHERE id = sessions.course_id)
                       WHERE id = (SELECT id FROM sessions s WHERE s.course_id = sessions.course_id
                                   ORDER BY started_at DESC, id DESC LIMIT 1)""")
                for course in self.db.execute("SELECT id FROM courses").fetchall():
                    self._find_place(course["id"])

    def _add_column(self, table, name, kind):
        """Returns whether it was missing."""
        missing = name not in [column["name"] for column in self.db.execute(f"PRAGMA table_info({table})")]
        if missing:
            self.db.execute(f"ALTER TABLE {table} ADD COLUMN {name} {kind}")
        return missing

    def close(self):
        self.db.close()

    # ---- settings

    def setting(self, name, default=""):
        found = self.db.execute("SELECT value FROM settings WHERE name = ?", (name,)).fetchone()
        return found["value"] if found else default

    def save_setting(self, name, value):
        self.db.execute("INSERT OR REPLACE INTO settings (name, value) VALUES (?, ?)", (name, value))

    # ---- courses

    def new_material_path(self):
        return self.materials / f"{uuid.uuid4().hex}.pdf"

    def add_pdf(self, name, source, page_count, url=""):
        """Keep our own copy, so moving or deleting the original breaks nothing."""
        source = Path(source)
        if source.parent != self.materials:
            target = self.new_material_path()
            shutil.copyfile(source, target)
            source = target
        return self.db.execute(
            "INSERT INTO courses (name, kind, file, url, page_count, created_at) VALUES (?, 'pdf', ?, ?, ?, ?)",
            (name, source.name, url, page_count, time.time()),
        ).lastrowid

    def add_link(self, name, url, start=""):
        """`start` is where to begin, if that isn't the link itself."""
        return self.db.execute(
            "INSERT INTO courses (name, kind, url, last_url, created_at) VALUES (?, 'link', ?, ?, ?)",
            (name, url, start or url, time.time()),
        ).lastrowid

    COURSE_QUERY = """
        SELECT c.*, COUNT(s.id) AS session_count,
               COALESCE(SUM(s.ended_at - s.started_at), 0) AS total_seconds,
               MAX(s.ended_at) AS last_studied,
               COALESCE(SUM(s.ended_at IS NOT NULL AND NOT s.submitted), 0) AS reports_due
        FROM courses c LEFT JOIN sessions s ON s.course_id = c.id AND s.deleted_at IS NULL
    """

    def courses(self):
        return self.db.execute(
            self.COURSE_QUERY + " WHERE c.deleted_at IS NULL GROUP BY c.id ORDER BY COALESCE(MAX(s.started_at), c.created_at) DESC"
        ).fetchall()

    def course(self, course_id):
        return self.db.execute(self.COURSE_QUERY + " WHERE c.id = ? GROUP BY c.id", (course_id,)).fetchone()

    def pdf_path(self, course):
        return self.materials / course["file"]

    def change_course(self, course_id, name, colour="", letter="", shape="book"):
        self.db.execute("UPDATE courses SET name = ?, colour = ?, letter = ?, shape = ? WHERE id = ?",
                        (name, colour, letter, shape, course_id))

    def delete_course(self, course_id):
        """Move a course to Recently deleted. Its PDF, sessions and reports all stay."""
        self.db.execute("UPDATE courses SET deleted_at = ? WHERE id = ?", (time.time(), course_id))

    def restore_course(self, course_id):
        self.db.execute("UPDATE courses SET deleted_at = NULL WHERE id = ?", (course_id,))

    def erase_course(self, course_id):
        """Really delete a course. Only possible from Recently deleted."""
        course = self.course(course_id)
        if course["deleted_at"] is None:
            raise ValueError("Only a deleted course can be erased")
        self.db.execute("DELETE FROM courses WHERE id = ?", (course_id,))
        if course["file"]:
            try:
                self.pdf_path(course).unlink(missing_ok=True)
            except OSError:
                pass  # still open somewhere; an unused copy is harmless

    # ---- the videos of a playlist

    def videos(self, course_id):
        return self.db.execute("SELECT * FROM videos WHERE course_id = ? ORDER BY number", (course_id,)).fetchall()

    def set_videos(self, course_id, videos):
        """The playlist as it is now. Videos that stay keep their title and time."""
        with self.db:
            self.db.execute("BEGIN")
            old = {one["video"]: one for one in self.videos(course_id)}
            self.db.execute("DELETE FROM videos WHERE course_id = ?", (course_id,))
            for number, video in enumerate(videos, 1):
                title, seconds = (old[video]["title"], old[video]["seconds"]) if video in old else ("", 0)
                self.db.execute("INSERT OR IGNORE INTO videos VALUES (?, ?, ?, ?, ?)",
                                (course_id, video, number, title, seconds))
            self.db.execute("UPDATE courses SET page_count = ? WHERE id = ?", (len(videos), course_id))

    def video(self, course_id, video):
        return self.db.execute("SELECT * FROM videos WHERE course_id = ? AND video = ?", (course_id, video)).fetchone()

    def name_video(self, video, title):
        self.db.execute("UPDATE videos SET title = ? WHERE video = ?", (title, video))

    def save_video_time(self, course_id, video, seconds):
        self.db.execute("UPDATE videos SET seconds = ? WHERE course_id = ? AND video = ?", (seconds, course_id, video))

    def choose_video(self, course_id, number, url):
        """Start here next time."""
        self.db.execute("UPDATE courses SET page = ?, last_url = ? WHERE id = ?", (number, url, course_id))

    # ---- totals for the home screen

    def _study_days(self):
        """{date: seconds studied}, counting each session on the day it started."""
        days = {}
        for started, ended in self.db.execute(
                """SELECT s.started_at, s.ended_at FROM sessions s JOIN courses c ON c.id = s.course_id
                   WHERE s.ended_at IS NOT NULL AND s.deleted_at IS NULL AND c.deleted_at IS NULL"""):
            day = date.fromtimestamp(started)
            days[day] = days.get(day, 0) + ended - started
        return days

    def week(self, today=None):
        """The last seven days, oldest first, as (date, seconds)."""
        today, days = today or date.today(), self._study_days()
        return [(day, days.get(day, 0)) for day in (today - timedelta(back) for back in range(6, -1, -1))]

    def streak(self, today=None):
        """Days in a row with a session. Today only counts once you have studied."""
        day, days = today or date.today(), self._study_days()
        if day not in days:
            day -= timedelta(1)
        count = 0
        while day in days:
            count += 1
            day -= timedelta(1)
        return count

    # ---- sessions

    def start_session(self, course_id, now=None):
        now = now or time.time()
        return self.db.execute(
            """INSERT INTO sessions (course_id, started_at, last_seen, start_page, end_page, end_url, end_scroll)
               SELECT id, ?, ?, page, page, last_url, scroll FROM courses WHERE id = ?""",
            (now, now, course_id),
        ).lastrowid

    def _find_place(self, course_id):
        """Continue where the newest session that isn't deleted ended, or at the start if there is none."""
        last = self.db.execute(
            """SELECT end_page, end_url, end_scroll FROM sessions WHERE course_id = ? AND deleted_at IS NULL
               ORDER BY started_at DESC, id DESC LIMIT 1""", (course_id,)).fetchone()
        page, url, scroll = last or (1, "", 0)
        self.db.execute("UPDATE courses SET page = MAX(?, 1), last_url = COALESCE(NULLIF(?, ''), url), scroll = ? "
                        "WHERE id = ?", (page, url, scroll, course_id))

    def save_progress(self, session_id, page=0, url="", scroll=0, place="", count=0, now=None):
        """Called every few seconds, so even a power cut loses almost nothing."""
        with self.db:
            self.db.execute("BEGIN")
            self.db.execute(
                """UPDATE sessions SET last_seen = ?, end_page = ?, end_place = ?,
                   end_url = COALESCE(NULLIF(?, ''), end_url), end_scroll = ? WHERE id = ?""",
                (now or time.time(), page, place, url, scroll, session_id),
            )
            self.db.execute(
                """UPDATE courses SET page = MAX(?, 1), last_url = COALESCE(NULLIF(?, ''), last_url), scroll = ?,
                   page_count = COALESCE(NULLIF(?, 0), page_count)
                   WHERE id = (SELECT course_id FROM sessions WHERE id = ?)""",
                (page, url, scroll, count, session_id),
            )

    def end_session(self, session_id):
        self.db.execute(
            "UPDATE sessions SET ended_at = last_seen WHERE id = ? AND ended_at IS NULL", (session_id,)
        )

    def recover(self):
        """Close sessions cut off by a crash, at the last moment they were seen."""
        return self.db.execute("UPDATE sessions SET ended_at = last_seen WHERE ended_at IS NULL").rowcount

    def sessions(self, course_id):
        """Newest first, each with its number in the course."""
        return self.db.execute(
            """SELECT *, ROW_NUMBER() OVER (ORDER BY started_at, id) AS number
               FROM sessions WHERE course_id = ? AND deleted_at IS NULL ORDER BY number DESC""",
            (course_id,),
        ).fetchall()

    def session(self, session_id):
        return self.db.execute("SELECT * FROM sessions WHERE id = ?", (session_id,)).fetchone()

    def save_report(self, session_id, title, html):
        self.db.execute("UPDATE sessions SET title = ?, report = ? WHERE id = ?", (title, html, session_id))

    def submit_report(self, session_id, done=True):
        self.db.execute("UPDATE sessions SET submitted = ? WHERE id = ?", (int(done), session_id))

    def reports_to_write(self):
        """Finished sessions without a submitted report, newest first."""
        return self.db.execute(
            """SELECT s.*, c.name FROM sessions s JOIN courses c ON c.id = s.course_id
               WHERE s.ended_at IS NOT NULL AND NOT s.submitted AND s.deleted_at IS NULL AND c.deleted_at IS NULL
               ORDER BY s.started_at DESC"""
        ).fetchall()

    def delete_session(self, session_id):
        """Move a session and its report to Recently deleted."""
        self._set_session_deleted(session_id, time.time())

    def restore_session(self, session_id):
        self._set_session_deleted(session_id, None)

    def _set_session_deleted(self, session_id, when):
        with self.db:
            self.db.execute("BEGIN")
            self.db.execute("UPDATE sessions SET deleted_at = ? WHERE id = ?", (when, session_id))
            self._find_place(self.session(session_id)["course_id"])

    def erase_session(self, session_id):
        self.db.execute("DELETE FROM sessions WHERE id = ? AND deleted_at IS NOT NULL", (session_id,))

    def deleted_courses(self):
        return self.db.execute(
            self.COURSE_QUERY + " WHERE c.deleted_at IS NOT NULL GROUP BY c.id ORDER BY c.deleted_at DESC"
        ).fetchall()

    def deleted_sessions(self):
        """Deleted sessions of courses that still exist; the others come back with their course."""
        return self.db.execute(
            """SELECT s.*, c.name FROM sessions s JOIN courses c ON c.id = s.course_id
               WHERE s.deleted_at IS NOT NULL AND c.deleted_at IS NULL ORDER BY s.deleted_at DESC"""
        ).fetchall()

    # ---- the weekly plan

    def slots(self, weekday=None):
        """Planned study times, in order, with their course's name."""
        return self.db.execute(
            """SELECT p.*, c.name, c.colour, c.letter, c.shape FROM slots p JOIN courses c ON c.id = p.course_id
               WHERE c.deleted_at IS NULL AND (? IS NULL OR p.weekday = ?) ORDER BY p.weekday, p.start, p.id""",
            (weekday, weekday),
        ).fetchall()

    def add_slot(self, course_id, weekday, start, minutes):
        return self.db.execute("INSERT INTO slots (course_id, weekday, start, minutes) VALUES (?, ?, ?, ?)",
                               (course_id, weekday, start, minutes)).lastrowid

    def change_slot(self, slot_id, course_id, weekday, start, minutes):
        self.db.execute("UPDATE slots SET course_id = ?, weekday = ?, start = ?, minutes = ? WHERE id = ?",
                        (course_id, weekday, start, minutes, slot_id))

    def change_slots(self, slot_ids, course_id=None, weekday=None, start=None, minutes=None):
        """Changes several study times together. What is None stays as it is; doubles that result are dropped."""
        with self.db:
            self.db.execute("BEGIN")
            seen = set()
            for slot in [slot for slot in self.slots() if slot["id"] in slot_ids]:
                key = tuple(slot[name] if new is None else new for name, new in (
                    ("course_id", course_id), ("weekday", weekday), ("start", start), ("minutes", minutes)))
                if key in seen:
                    self.delete_slot(slot["id"])
                else:
                    self.change_slot(slot["id"], *key)
                seen.add(key)

    def delete_slot(self, slot_id):
        self.db.execute("DELETE FROM slots WHERE id = ?", (slot_id,))

    def set_timetable(self, wanted):
        """Replaces the whole weekly plan with these (course id, weekday, start, minutes), all or nothing.

        Times that stay the same are left alone, and so are those of deleted courses.
        """
        wanted = set(wanted)
        with self.db:
            self.db.execute("BEGIN")
            for slot in self.slots():
                key = slot["course_id"], slot["weekday"], slot["start"], slot["minutes"]
                if key in wanted:
                    wanted.remove(key)
                else:
                    self.delete_slot(slot["id"])
            for key in sorted(wanted):
                self.add_slot(*key)

    def studied_on(self, day):
        """{course id: seconds} for sessions that started on this date."""
        start = datetime.combine(day, datetime.min.time())
        return dict(self.db.execute(
            """SELECT course_id, SUM(COALESCE(ended_at, last_seen) - started_at) FROM sessions
               WHERE started_at >= ? AND started_at < ? AND deleted_at IS NULL GROUP BY course_id""",
            (start.timestamp(), (start + timedelta(1)).timestamp())).fetchall())
