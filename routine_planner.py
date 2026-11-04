# routine_planner.py
"""
Smart study-plan engine for StudyBuddy.

Instead of cycling through subjects (Day 1 = A, Day 2 = B, ...), the planner
analyses every subject and builds a time-blocked schedule:

1. Weighting - each subject gets a weight from its priority (exam weightage),
   difficulty and the student's confidence (low confidence => more time).
2. Capacity - every day's real study capacity is computed from daily hours
   (weekday / weekend), the study window, fixed commitments taken from the
   weekly timetable, an optional light day, exam days and the eve of exams.
3. Demand - total time is split between subjects in proportion to weight,
   respecting each subject's own exam date (a subject only receives time
   from days before its exam). Optional "hours needed" estimates are honoured
   and checked for feasibility.
4. Scheduling - each slot goes to the subject with the highest required pace
   (remaining need / remaining available time) - a least-laxity / earliest-
   deadline strategy - boosted by priority, with interleaving rules (no more
   than two back-to-back sessions of a subject, per-day caps).
5. Cognitive ordering - the hardest subjects are placed in the student's peak
   focus hours; lighter work goes to low-energy hours.
6. Spaced repetition - every learning day schedules short recall reviews
   at +1, +3 and +7 days (Ebbinghaus forgetting curve).
7. Phases - learning -> final revision (~20% of each subject's window) with a
   timed mock test before every exam.
8. Topic sequencing - sub-topics are distributed in order across the actual
   learning sessions of each subject, and revision sessions cycle through all
   of them so nothing is left uncovered.

The result is a structured dict (days -> timed sessions) plus an analysis
section (allocation, insights, warnings).
"""
from __future__ import annotations

import datetime as dt
import math
from dataclasses import dataclass, field

DAY_NAMES = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
PEAK_HOURS = {"morning": 9 * 60, "afternoon": 14 * 60, "evening": 18 * 60, "night": 21 * 60}
REVIEW_INTERVALS = (1, 3, 7)          # spaced-repetition offsets in days
MIN_SESSION = 25                       # never create a session shorter than this (minutes)
MAX_PLAN_DAYS = 365
GENERIC_STAGES = (
    (0.40, "Core concepts & theory"),
    (0.70, "Worked examples & problem solving"),
    (1.01, "Practice questions & weak areas"),
)


class PlanError(ValueError):
    """Raised for invalid planner input (message is safe to show to users)."""


# ─────────────────────────── helpers ───────────────────────────
def _clamp(v, lo, hi):
    return max(lo, min(hi, v))


def _to_int(v, default, lo, hi):
    try:
        return int(_clamp(int(float(v)), lo, hi))
    except (TypeError, ValueError):
        return default


def _to_float(v, default=None, lo=0.0, hi=10_000.0):
    try:
        if v is None or str(v).strip() == "":
            return default
        return float(_clamp(float(v), lo, hi))
    except (TypeError, ValueError):
        return default


def _parse_date(v):
    if not v:
        return None
    if isinstance(v, dt.date):
        return v
    try:
        return dt.date.fromisoformat(str(v).strip()[:10])
    except ValueError:
        return None


def _parse_hhmm(v, default):
    """'09:30' -> 570 minutes after midnight. '24:00' is allowed as end of day."""
    try:
        h, m = str(v).strip().split(":")[:2]
        minutes = int(h) * 60 + int(m)
        return _clamp(minutes, 0, 24 * 60)
    except (ValueError, AttributeError):
        return default


def _fmt(minutes):
    minutes = int(round(minutes))
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def _hours(minutes):
    return round(minutes / 60.0, 1)


# ─────────────────────────── model ───────────────────────────
@dataclass
class Subject:
    name: str
    priority: int = 3        # 1-5: importance / exam weightage
    difficulty: int = 3      # 1-5
    confidence: int = 3      # 1-5: how well the student already knows it
    exam_date: dt.date | None = None
    topics: list = field(default_factory=list)
    hours: float | None = None   # optional estimate of hours needed

    weight: float = 0.0
    demand: float = 0.0
    assigned: float = 0.0
    last_practice_day: int = -99
    last_learn_day: int = -1

    def compute_weight(self):
        pf = 0.6 + 0.2 * self.priority        # 0.8 .. 1.6
        df = 0.7 + 0.15 * self.difficulty     # 0.85 .. 1.45
        gf = 1.7 - 0.2 * self.confidence      # 1.5 .. 0.7  (weaker => more time)
        self.weight = pf * df * gf
        return self.weight

    @property
    def reasons(self):
        r = []
        if self.priority >= 4:
            r.append("high priority")
        elif self.priority <= 2:
            r.append("lower priority")
        if self.difficulty >= 4:
            r.append("difficult")
        elif self.difficulty <= 2:
            r.append("easier")
        if self.confidence <= 2:
            r.append("low confidence")
        elif self.confidence >= 4:
            r.append("already confident")
        return r


def _split_topics(v):
    if not v:
        return []
    if isinstance(v, (list, tuple)):
        items = v
    else:
        text = str(v).replace("\n", ";")
        sep = ";" if ";" in text else ","
        items = text.split(sep)
    out, seen = [], set()
    for t in items:
        t = str(t).strip(" -•\t")
        if t and t.lower() not in seen:
            seen.add(t.lower())
            out.append(t[:80])
    return out[:40]


def parse_subjects(raw):
    """Accepts a list of names or dicts. Duplicate names are merged."""
    if isinstance(raw, str):
        raw = [x for x in raw.split(",")]
    subjects, index = [], {}
    for item in raw or []:
        if isinstance(item, str):
            item = {"name": item}
        if not isinstance(item, dict):
            continue
        name = str(item.get("name", "")).strip()[:60]
        if not name:
            continue
        s = Subject(
            name=name,
            priority=_to_int(item.get("priority"), 3, 1, 5),
            difficulty=_to_int(item.get("difficulty"), 3, 1, 5),
            confidence=_to_int(item.get("confidence"), 3, 1, 5),
            exam_date=_parse_date(item.get("exam_date")),
            topics=_split_topics(item.get("topics")),
            hours=_to_float(item.get("hours"), None, 0.5, 1000),
        )
        key = name.lower()
        if key in index:  # merge duplicates: keep the stronger signals
            old = index[key]
            old.priority = max(old.priority, s.priority)
            old.difficulty = max(old.difficulty, s.difficulty)
            old.confidence = min(old.confidence, s.confidence)
            old.topics += [t for t in s.topics if t not in old.topics]
            continue
        index[key] = s
        subjects.append(s)
    return subjects


@dataclass
class PlanOptions:
    start_date: dt.date
    end_date: dt.date               # final exam date (exclusive horizon end)
    weekday_minutes: int = 240
    weekend_minutes: int = 240
    window_start: int = 9 * 60
    window_end: int = 21 * 60
    session_len: int = 50
    break_len: int = 10
    long_break_len: int = 25
    long_break_every: int = 3
    peak: str = "morning"
    light_day: int | None = None    # weekday index (0=Mon) with reduced load
    busy: dict = field(default_factory=dict)   # weekday index -> set(hour)
    revision_ratio: float = 0.2
    now: dt.datetime | None = None


def parse_options(data, subjects):
    today = (data.get("_today") and _parse_date(data["_today"])) or dt.date.today()
    start = _parse_date(data.get("start_date")) or today
    if start < today:
        start = today

    exam = _parse_date(data.get("exam_date"))
    if not exam:
        days_left = _to_int(data.get("days_left"), 0, 0, MAX_PLAN_DAYS)
        if days_left > 0:
            exam = start + dt.timedelta(days=days_left)
    subject_dates = [s.exam_date for s in subjects if s.exam_date]
    if not exam and subject_dates:
        exam = max(subject_dates)
    if not exam:
        raise PlanError("Provide the number of days until the exam or an exam date.")
    if exam <= start:
        raise PlanError("The exam date must be after the start date.")
    if (exam - start).days > MAX_PLAN_DAYS:
        raise PlanError(f"Plans are limited to {MAX_PLAN_DAYS} days.")

    # subject exam dates must lie inside (start, exam]; later dates extend the horizon
    for s in subjects:
        if s.exam_date and s.exam_date <= start:
            s.exam_date = None
    if subject_dates:
        exam = max([exam] + [s.exam_date for s in subjects if s.exam_date])
    for s in subjects:
        if not s.exam_date:
            s.exam_date = exam

    weekday_h = _to_float(data.get("daily_hours"), 4.0, 0.5, 16)
    weekend_h = _to_float(data.get("weekend_hours"), weekday_h, 0.0, 16)

    ws = _parse_hhmm(data.get("window_start"), 9 * 60)
    we = _parse_hhmm(data.get("window_end"), 21 * 60)
    if we - ws < 60:
        raise PlanError("The daily study window must be at least one hour long.")

    session_len = _to_int(data.get("session_minutes"), 50, MIN_SESSION, 180)
    break_len = _to_int(data.get("break_minutes"), 10, 0, 60)

    peak = str(data.get("peak_time", "morning")).lower()
    if peak not in PEAK_HOURS:
        peak = "morning"

    light = data.get("light_day")
    light_idx = DAY_NAMES.index(light) if light in DAY_NAMES else None

    busy = {}
    for day, hours in (data.get("busy") or {}).items():
        if day in DAY_NAMES:
            hs = set()
            for h in hours or []:
                m = _parse_hhmm(h, None)
                if m is not None:
                    hs.add(m // 60)
            busy[DAY_NAMES.index(day)] = hs

    now = None
    if start == dt.date.today():
        now = dt.datetime.now()

    return PlanOptions(
        start_date=start,
        end_date=exam,
        weekday_minutes=int(weekday_h * 60),
        weekend_minutes=int(weekend_h * 60),
        window_start=ws,
        window_end=we,
        session_len=session_len,
        break_len=break_len,
        long_break_len=max(break_len * 2, 20) if break_len else 0,
        peak=peak,
        light_day=light_idx,
        busy=busy,
        revision_ratio=_to_float(data.get("revision_ratio"), 0.2, 0.0, 0.5),
        now=now,
    )


# ─────────────────────────── layout ───────────────────────────
def _free_intervals(start, end, busy_hours):
    intervals = [(start, end)]
    for h in sorted(busy_hours or ()):
        bs, be = h * 60, h * 60 + 60
        nxt = []
        for s, e in intervals:
            if be <= s or bs >= e:
                nxt.append((s, e))
                continue
            if s < bs:
                nxt.append((s, bs))
            if be < e:
                nxt.append((be, e))
        intervals = nxt
    return [(s, e) for s, e in intervals if e - s >= MIN_SESSION]


def _place_blocks(blocks, intervals, opt, cursor):
    """Place [(kind, minutes)] sequentially into free intervals, adding breaks."""
    placed, learn_count = [], 0
    for kind, length in blocks:
        done = False
        for s, e in intervals:
            begin = max(s, cursor)
            if e - begin >= length:
                placed.append({"kind": kind, "start": begin, "end": begin + length})
                done = True
                break
            if kind == "learn" and e - begin >= MIN_SESSION and length > MIN_SESSION:
                # shrink a learning block to use the remaining gap
                placed.append({"kind": kind, "start": begin, "end": e})
                done = True
                break
        if not done:
            continue
        last = placed[-1]
        if kind == "learn":
            learn_count += 1
            long_due = opt.long_break_len and learn_count % opt.long_break_every == 0
            cursor = last["end"] + (opt.long_break_len if long_due else opt.break_len)
        else:
            cursor = last["end"] + opt.break_len
    return placed


def _layout_day(cap, intervals, opt, review_len, review_first):
    """Turn a minute budget into concrete timed slots."""
    if cap < MIN_SESSION or not intervals:
        return []
    L = opt.session_len
    blocks = []
    if review_len and cap >= L + review_len:
        n = int((cap - review_len) // L)
        rest = cap - review_len - n * L
        blocks = [("learn", L)] * n
        if rest >= MIN_SESSION:
            blocks.append(("learn", int(rest)))
        if review_first:
            blocks.insert(0, ("review", review_len))
        else:
            blocks.append(("review", review_len))
    else:
        n = int(cap // L)
        rest = cap - n * L
        blocks = [("learn", L)] * n
        if rest >= MIN_SESSION:
            blocks.append(("learn", int(rest)))
        if not blocks:
            blocks = [("learn", int(cap))]

    total_study = sum(b[1] for b in blocks)
    n_breaks = max(0, len(blocks) - 1)
    span = total_study + n_breaks * opt.break_len
    lo = intervals[0][0]
    hi = intervals[-1][1]
    # centre the study block around the peak focus hour
    ideal = PEAK_HOURS[opt.peak] - span / 3
    ideal = int(_clamp(ideal, lo, max(lo, hi - span)) // 60 * 60)
    ideal = max(ideal, lo)

    best = _place_blocks(blocks, intervals, opt, ideal)
    if sum(b["end"] - b["start"] for b in best) < total_study and ideal > lo:
        alt = _place_blocks(blocks, intervals, opt, lo)
        if sum(b["end"] - b["start"] for b in alt) > sum(b["end"] - b["start"] for b in best):
            best = alt
    return best


# ─────────────────────────── planner ───────────────────────────
class StudyPlanner:
    def __init__(self, subjects, opt: PlanOptions):
        if not subjects:
            raise PlanError("Add at least one subject.")
        if len(subjects) > 25:
            raise PlanError("Please limit the plan to 25 subjects.")
        self.subjects = subjects
        self.opt = opt
        self.days = [opt.start_date + dt.timedelta(days=i)
                     for i in range((opt.end_date - opt.start_date).days)]
        self.warnings, self.insights = [], []
        for s in subjects:
            s.compute_weight()

    # -- per-day budget ---------------------------------------------------
    def _day_budget(self, idx, day):
        opt = self.opt
        wd = day.weekday()
        cap = opt.weekend_minutes if wd >= 5 else opt.weekday_minutes
        notes = []
        if opt.light_day is not None and wd == opt.light_day:
            cap *= 0.4
            notes.append("Light day - reduced load to recharge")
        exams_today = [s for s in self.subjects if s.exam_date == day]
        if exams_today:
            cap *= 0.5
            notes.append("Exam day - lighter load")
        elif any(s.exam_date == day + dt.timedelta(days=1) for s in self.subjects):
            cap *= 0.75
            notes.append("Day before an exam - finish early and sleep well")

        ws = opt.window_start
        if idx == 0 and opt.now is not None:
            nxt = (opt.now.hour + 1) * 60  # start from the next full hour
            ws = max(ws, nxt)
        intervals = _free_intervals(ws, opt.window_end, opt.busy.get(wd, set()))
        free = sum(e - s for s, e in intervals)
        if free and cap > free * 0.85:
            if cap - free * 0.85 >= 30 and opt.busy.get(wd):
                notes.append("Capacity limited by timetable commitments")
            cap = free * 0.85  # leave room for breaks
        return int(cap), intervals, notes, exams_today

    # -- main ---------------------------------------------------------------
    def build(self):
        opt = self.opt
        L = opt.session_len
        n_days = len(self.days)
        budgets = [self._day_budget(i, d) for i, d in enumerate(self.days)]

        # estimated learning capacity per day (review block ~ 30 min)
        est_learn = []
        for cap, intervals, _, _ in budgets:
            slots = _layout_day(cap, intervals, opt, 30, False)
            est_learn.append(sum(s["end"] - s["start"] for s in slots if s["kind"] == "learn"))
        suffix = [0] * (n_days + 1)
        for i in range(n_days - 1, -1, -1):
            suffix[i] = suffix[i + 1] + est_learn[i]
        total_cap = suffix[0]
        if total_cap <= 0:
            raise PlanError("No study time available - widen the study window, increase daily hours "
                            "or free some timetable slots.")

        exam_idx = {}
        for s in self.subjects:
            exam_idx[s.name] = min(n_days, (s.exam_date - opt.start_date).days)

        self._compute_demand(est_learn, exam_idx, total_cap)

        # revision phase & mock tests
        rev_start, mock_day = {}, {}
        groups = {}
        for s in self.subjects:
            window = exam_idx[s.name]
            rev_days = 0 if window < 3 else min(10, max(1, round(window * opt.revision_ratio)))
            if opt.revision_ratio == 0:
                rev_days = 0
            rev_start[s.name] = window - rev_days
            if rev_days:
                groups.setdefault(s.exam_date, []).append(s)
        for exam_date, members in groups.items():
            members.sort(key=lambda x: -x.weight)
            last = exam_idx[members[0].name] - 1
            first = rev_start[members[0].name]
            day_i = last
            for s in members:
                mock_day[s.name] = day_i
                day_i -= 1
                if day_i < first:
                    day_i = last

        review_queue = []  # [due_idx, subject_name, [learn_session refs]]
        out_days = []
        rr_counts = {s.name: 0 for s in self.subjects}
        all_sessions = []

        for i, day in enumerate(self.days):
            cap, intervals, notes, exams_today = budgets[i]
            active = [s for s in self.subjects if i < exam_idx[s.name]]
            day_out = {
                "date": day.isoformat(),
                "label": day.strftime("%a, %d %b %Y"),
                "weekday": DAY_NAMES[day.weekday()],
                "day_number": i + 1,
                "notes": list(notes),
                "events": [f"Exam: {s.name}" for s in exams_today],
                "sessions": [],
            }
            # drop reviews for subjects whose exam has passed
            review_queue = [r for r in review_queue if i < exam_idx[r[1]]]
            due = [r for r in review_queue if r[0] <= i]
            due_subjects = []
            for r in sorted(due, key=lambda r: r[0]):
                if r[1] not in due_subjects:
                    due_subjects.append(r[1])
            due_subjects = due_subjects[:5]
            review_len = int(_clamp(10 * len(due_subjects), 20, max(30, min(L, 50)))) if active else 0
            review_first = opt.peak in ("evening", "night")
            slots = _layout_day(cap, intervals, opt, review_len, review_first) if active else []

            if not active:
                day_out["phase"] = "done"
                out_days.append(day_out)
                continue

            learn_slots = [s for s in slots if s["kind"] == "learn"]
            review_slots = [s for s in slots if s["kind"] == "review"]

            # mock tests: merge the first two learning slots
            mocks = [s for s in active if mock_day.get(s.name) == i]
            for s in mocks:
                if not learn_slots:
                    break
                ordered = sorted(learn_slots, key=lambda x: x["start"])
                block = ordered[0]
                learn_slots.remove(block)
                if len(ordered) > 1 and ordered[1]["start"] - block["end"] <= max(opt.long_break_len, opt.break_len):
                    nxt = ordered[1]
                    learn_slots.remove(nxt)
                    block = {"kind": "learn", "start": block["start"], "end": nxt["end"]}
                sess = self._session(block, s, "mock", i)
                sess["label"] = "Timed mock test - full paper, then mark & analyse mistakes"
                day_out["sessions"].append(sess)
                s.assigned += block["end"] - block["start"]

            # choose subjects for the remaining learning slots
            picks = self._pick_subjects(i, learn_slots, active, exam_idx, suffix)
            placed = self._order_by_energy(learn_slots, picks)
            for slot, s in placed:
                kind = "revision" if i >= rev_start[s.name] else "learn"
                sess = self._session(slot, s, kind, i)
                day_out["sessions"].append(sess)
                if kind == "learn":
                    for off in REVIEW_INTERVALS:
                        if i + off < exam_idx[s.name]:
                            self._queue_review(review_queue, i + off, s.name, sess)

            # spaced-repetition review / quick practice slot
            for slot in review_slots:
                if due_subjects:
                    served = []
                    for name in due_subjects:
                        refs = []
                        for r in list(review_queue):
                            if r[1] == name and r[0] <= i:
                                refs.extend(r[2])
                                review_queue.remove(r)
                        served.append((name, refs))
                    sess = {
                        "kind": "review", "subject": "Spaced review",
                        "start": slot["start"], "end": slot["end"],
                        "_review": served, "difficulty": 1,
                    }
                else:
                    s = min(active, key=lambda x: (x.last_practice_day, x.confidence, -x.weight))
                    s.last_practice_day = i
                    s.assigned += slot["end"] - slot["start"]
                    sess = self._session(slot, s, "practice", i)
                    sess["label"] = "Quick drill - flashcards / short problems on weak areas"
                day_out["sessions"].append(sess)

            day_out["sessions"].sort(key=lambda x: x["start"])
            all_sessions.extend(day_out["sessions"])
            phases = {x["kind"] for x in day_out["sessions"]}
            if "mock" in phases or ("revision" in phases and "learn" not in phases):
                day_out["phase"] = "revision"
            elif "learn" in phases:
                day_out["phase"] = "learning"
            else:
                day_out["phase"] = "light"
            out_days.append(day_out)

        self._label_topics(all_sessions)
        return self._finalise(out_days, all_sessions, total_cap, exam_idx, est_learn)

    # -- demand allocation --------------------------------------------------
    def _compute_demand(self, est_learn, exam_idx, total_cap):
        base = {s.name: 0.0 for s in self.subjects}
        for i, cap in enumerate(est_learn):
            active = [s for s in self.subjects if i < exam_idx[s.name]]
            w = sum(s.weight for s in active)
            for s in active:
                base[s.name] += cap * s.weight / w if w else 0
        fixed = [s for s in self.subjects if s.hours]
        flexible = [s for s in self.subjects if not s.hours]
        F = sum(s.hours * 60 for s in fixed)

        for s in fixed:
            window_cap = sum(est_learn[:exam_idx[s.name]])
            if s.hours * 60 > window_cap * 0.9:
                self.warnings.append(
                    f"{s.name}: you estimated {s.hours:g}h but only about {_hours(window_cap)}h of "
                    f"study time exists before its exam - consider more daily hours or an earlier start."
                )

        if not fixed:
            for s in self.subjects:
                s.demand = base[s.name]
            return
        if F >= total_cap:
            self.warnings.append(
                f"Your estimates need {_hours(F)}h but the plan has about {_hours(total_cap)}h. "
                f"Time is scaled down by importance - increase daily hours to fully cover everything."
            )
            for s in fixed:
                s.demand = s.hours * 60 * total_cap / F
            for s in flexible:
                s.demand = base[s.name] * 0.15
            return
        remaining = total_cap - F
        for s in fixed:
            s.demand = s.hours * 60
        if flexible:
            b = sum(base[s.name] for s in flexible) or 1
            for s in flexible:
                s.demand = base[s.name] / b * remaining
        else:
            for s in fixed:
                s.demand = s.hours * 60 * total_cap / F
            self.insights.append(
                f"Your estimates ({_hours(F)}h) fit comfortably in the {_hours(total_cap)}h available - "
                f"the spare time is used for extra practice, weighted by priority."
            )

    # -- slot assignment ----------------------------------------------------
    def _pick_subjects(self, i, slots, active, exam_idx, suffix):
        picks = []
        if not slots:
            return picks
        day_total = sum(s["end"] - s["start"] for s in slots)
        avg_len = day_total / len(slots)
        n = len(slots)
        counts = {s.name: 0 for s in active}

        # daily quota (in slots) = required pace x today's capacity, boosted by priority.
        # Pace = remaining need / remaining time before *this subject's* exam, so
        # subjects with near deadlines automatically get a larger share today.
        quota = {}
        for s in active:
            need = s.demand - s.assigned
            window = day_total + suffix[i + 1] - suffix[exam_idx[s.name]]
            pace = need / max(window, 1) if need > 0 else 0
            quota[s.name] = pace * n * (0.85 + 0.075 * s.priority)
        # soft daily cap keeps variety, but never below what a subject genuinely needs today
        cap = {s.name: n if len(active) == 1 else max(2, math.ceil(n * 0.6), math.ceil(quota[s.name] + 0.5))
               for s in active}

        prev, run = None, 0
        for slot in sorted(slots, key=lambda x: -(x["end"] - x["start"])):
            length = slot["end"] - slot["start"]
            best, best_score = None, -1e18
            for s in active:
                need = s.demand - s.assigned
                if need > 0:
                    score = quota[s.name] - counts[s.name]
                    stale = i - s.last_learn_day
                    if stale > 1:  # keep every subject warm - don't let it disappear for days
                        score += 0.12 * min(stale - 1, 4)
                else:
                    score = -1 + s.weight / 10 + need / 1e5
                if counts[s.name] >= cap[s.name]:
                    score -= 10
                if s.name == prev:
                    factor = (0.95 if s.difficulty >= 4 else 0.75) if run < 2 else 0.2
                    score = score * factor if score >= 0 else score - (1 - factor)
                if score > best_score:
                    best, best_score = s, score
            picks.append((best, length))
            counts[best.name] += length / avg_len
            best.assigned += length
            best.last_learn_day = i
            run = run + 1 if best.name == prev else 1
            prev = best.name
        return picks

    def _order_by_energy(self, slots, picks):
        """Hardest subjects go into the slots closest to the student's peak hour."""
        if not slots:
            return []
        for s, length in picks:          # minutes are re-added for the final slots below
            s.assigned -= length
        picks = [s for s, _ in picks]
        peak = PEAK_HOURS[self.opt.peak]
        by_energy = sorted(slots, key=lambda x: abs(x["start"] - peak))
        ranked = sorted(picks, key=lambda s: (-s.difficulty, s.confidence, -s.weight))
        pairing = sorted(zip(by_energy, ranked), key=lambda p: p[0]["start"])
        slots_t = [p[0] for p in pairing]
        subj_t = [p[1] for p in pairing]
        # interleave: avoid 3-in-a-row, and back-to-back for easier subjects
        for k in range(1, len(subj_t)):
            same_prev = subj_t[k] is subj_t[k - 1]
            triple = k >= 2 and same_prev and subj_t[k - 1] is subj_t[k - 2]
            if triple or (same_prev and subj_t[k].difficulty < 4):
                for j in range(k + 1, len(subj_t)):
                    if subj_t[j] is not subj_t[k] and (j + 1 >= len(subj_t) or subj_t[j + 1] is not subj_t[k]):
                        subj_t[k], subj_t[j] = subj_t[j], subj_t[k]
                        break
        for s, slot in zip(subj_t, slots_t):
            s.assigned += slot["end"] - slot["start"]
        return list(zip(slots_t, subj_t))

    @staticmethod
    def _queue_review(queue, due, name, sess):
        for r in queue:
            if r[0] == due and r[1] == name:
                r[2].append(sess)
                return
        queue.append([due, name, [sess]])

    @staticmethod
    def _session(slot, s, kind, day_idx):
        return {
            "kind": kind, "subject": s.name, "start": slot["start"], "end": slot["end"],
            "difficulty": s.difficulty, "_subject": s, "_day": day_idx,
        }

    # -- topic sequencing ---------------------------------------------------
    def _label_topics(self, sessions):
        for s in self.subjects:
            learn = [x for x in sessions if x.get("_subject") is s and x["kind"] == "learn"]
            rev = [x for x in sessions if x.get("_subject") is s and x["kind"] == "revision"]
            T, N = len(s.topics), len(learn)
            s._coverage = 0
            if N:
                if T == 0:
                    stages = [next(lbl for lim, lbl in GENERIC_STAGES if k / N < lim) for k in range(N)]
                    totals = {lbl: stages.count(lbl) for lbl in stages}
                    seen = {}
                    for x, lbl in zip(learn, stages):
                        seen[lbl] = seen.get(lbl, 0) + 1
                        x["label"] = lbl + (f" ({seen[lbl]}/{totals[lbl]})" if totals[lbl] > 1 else "")
                elif T <= N:
                    parts = [0] * T
                    idxs = [min(T - 1, k * T // N) for k in range(N)]
                    for t in idxs:
                        parts[t] += 1
                    seen = [0] * T
                    for x, t in zip(learn, idxs):
                        seen[t] += 1
                        suffix = f" (part {seen[t]}/{parts[t]})" if parts[t] > 1 else ""
                        x["label"] = s.topics[t] + suffix
                        x["topics"] = [s.topics[t]]
                    s._coverage = T
                else:
                    for k, x in enumerate(learn):
                        chunk = s.topics[k * T // N:(k + 1) * T // N] or [s.topics[min(T - 1, k * T // N)]]
                        x["label"] = ", ".join(chunk)
                        x["topics"] = chunk
                    s._coverage = T
                    self.warnings.append(
                        f"{s.name}: {T} topics share {N} learning sessions - sessions cover several topics. "
                        f"Add study hours if these topics are long."
                    )
            elif T:
                self.warnings.append(f"{s.name}: no learning sessions fit before its exam - only revision is planned.")

            M = len(rev)
            if M:
                topics = s.topics or ["Key concepts & formulas", "Important questions", "Weak areas"]
                chunk = max(1, math.ceil(len(topics) / max(1, math.ceil(M * 0.6))))
                groups = [topics[k:k + chunk] for k in range(0, len(topics), chunk)]
                labels = []
                for k in range(M):
                    if k < len(groups):
                        labels.append("Revise: " + ", ".join(groups[k]))
                    elif (k - len(groups)) % 2 == 0:
                        labels.append("Past-paper / PYQ practice under timed conditions")
                    else:
                        labels.append("Fix mistakes & revisit weakest topics")
                for x, lbl in zip(rev, labels):
                    x["label"] = lbl
                if not N and s.topics:
                    s._coverage = min(len(s.topics), sum(len(g) for g in groups[:M]))

    # -- output -------------------------------------------------------------
    def _finalise(self, days, sessions, total_cap, exam_idx, est_learn):
        stats = {s.name: {"minutes": 0, "learn": 0, "revision": 0, "mock": 0, "practice": 0, "review": 0}
                 for s in self.subjects}
        n_reviews = 0
        for x in sessions:
            mins = x["end"] - x["start"]
            if x["kind"] == "review":
                n_reviews += 1
                items = []
                share = mins / max(1, len(x["_review"]))
                for name, refs in x["_review"]:
                    labels = []
                    for r in refs:
                        lbl = r.get("label", "")
                        base = lbl.split(" (part")[0]
                        if base and base not in labels:
                            labels.append(base)
                    items.append(f"{name}: {', '.join(labels[:3]) or 'recent material'}")
                    stats[name]["minutes"] += share
                    stats[name]["review"] += 1
                x["label"] = "Active recall (no notes) - " + "; ".join(items)
                x["items"] = items
            else:
                st = stats[x["subject"]]
                st["minutes"] += mins
                st[x["kind"]] += 1
            x["time"] = f"{_fmt(x['start'])} - {_fmt(x['end'])}"
            x["minutes"] = int(mins)
            x["start"] = _fmt(x["start"])
            x["end"] = _fmt(x["end"])
            x.setdefault("label", "")
            for k in [k for k in x if k.startswith("_")]:
                del x[k]

        total_minutes = sum(v["minutes"] for v in stats.values()) or 1
        per_subject = []
        for s in sorted(self.subjects, key=lambda s: -stats[s.name]["minutes"]):
            st = stats[s.name]
            per_subject.append({
                "name": s.name,
                "priority": s.priority, "difficulty": s.difficulty, "confidence": s.confidence,
                "exam_date": s.exam_date.isoformat(),
                "weight": round(s.weight, 2),
                "hours": _hours(st["minutes"]),
                "share": round(100 * st["minutes"] / total_minutes, 1),
                "sessions": st,
                "topics": len(s.topics),
                "topics_covered": getattr(s, "_coverage", 0),
                "reasons": s.reasons,
            })
        for d in days:
            d["total_minutes"] = sum(x["minutes"] for x in d["sessions"])
            d["total_hours"] = _hours(d["total_minutes"])

        self._build_insights(per_subject, days, total_minutes, n_reviews)
        study_days = [d for d in days if d["sessions"]]
        return {
            "summary": {
                "start_date": self.opt.start_date.isoformat(),
                "exam_date": self.opt.end_date.isoformat(),
                "days": len(days),
                "study_days": len(study_days),
                "total_hours": _hours(total_minutes),
                "sessions": sum(len(d["sessions"]) for d in days),
                "review_sessions": n_reviews,
                "mock_tests": sum(v["sessions"]["mock"] for v in per_subject),
                "avg_hours_per_day": _hours(total_minutes / max(1, len(study_days))),
                "peak_time": self.opt.peak,
                "session_minutes": self.opt.session_len,
            },
            "subjects": per_subject,
            "insights": self.insights,
            "warnings": self.warnings,
            "days": days,
        }

    def _build_insights(self, per_subject, days, total_minutes, n_reviews):
        ins = self.insights
        top = per_subject[0]
        why = f" ({', '.join(top['reasons'])})" if top["reasons"] else ""
        ins.insert(0, f"{top['name']} gets the most time - {top['hours']}h, {top['share']}% of the plan{why}.")
        if len(per_subject) > 1:
            low = per_subject[-1]
            if low["share"] < top["share"]:
                why = f" ({', '.join(low['reasons'])})" if low["reasons"] else ""
                ins.append(f"{low['name']} needs the least time - {low['hours']}h{why}.")
        ins.append(
            f"Hard subjects are scheduled in your {self.opt.peak} focus window; "
            f"lighter work and reviews are placed in lower-energy slots."
        )
        if n_reviews:
            ins.append(
                f"{n_reviews} spaced-repetition reviews (+1, +3, +7 days after learning) "
                f"are built in to fight the forgetting curve."
            )
        rev_days = sum(1 for d in days if d.get("phase") == "revision")
        if rev_days:
            ins.append(f"The last {rev_days} study day(s) before exams focus on revision, past papers and mock tests.")
        dates = sorted({p["exam_date"] for p in per_subject})
        if len(dates) > 1:
            ins.append("Subjects with earlier exams are front-loaded so each one is ready before its own exam day.")
        if self.opt.light_day is not None:
            ins.append(f"{DAY_NAMES[self.opt.light_day]}s are light days to prevent burnout.")
        if max(self.opt.weekday_minutes, self.opt.weekend_minutes) > 10 * 60:
            self.warnings.append("More than 10 hours a day is hard to sustain - watch for burnout.")
        for p in per_subject:
            if p["hours"] < 1 and len(days) >= 3:
                self.warnings.append(f"{p['name']} received under an hour - raise its priority or lower its confidence if it needs more.")


# ─────────────────────────── public API ───────────────────────────
def build_study_plan(data):
    """Validate the request payload and return the structured plan."""
    subjects = parse_subjects(data.get("subjects") or data.get("topics") or [])
    if not subjects:
        raise PlanError("Add at least one subject.")
    opt = parse_options(data, subjects)
    return StudyPlanner(subjects, opt).build()


def plan_to_text(plan):
    lines = []
    for d in plan["days"]:
        if not d["sessions"]:
            continue
        parts = [f"{x['time']} {x['subject']}" + (f" ({x['label']})" if x["label"] else "")
                 for x in d["sessions"]]
        events = f" [{'; '.join(d['events'])}]" if d["events"] else ""
        lines.append(f"📅 {d['label']}{events} → " + " | ".join(parts))
    return lines


def generate_routine(days_left, topics, include_dates=True):
    """Backward-compatible wrapper: returns one text line per day."""
    plan = build_study_plan({"days_left": days_left, "subjects": topics})
    lines = plan_to_text(plan)
    if not include_dates:
        lines = [f"Day {i + 1} → " + ln.split("→", 1)[1].strip() for i, ln in enumerate(lines)]
    return lines
