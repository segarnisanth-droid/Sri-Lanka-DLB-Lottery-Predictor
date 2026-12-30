"""DLB lottery results tracker, trend ticket generator and daily learner.

Usage:
    python3 Lottery.py              # daily learner (recommended, run daily)
    python3 Lottery.py --fixed      # all four cues at equal strength
    python3 Lottery.py --backtest   # test the method on past draws

PART 1 - scraper: fetches results for 8 DLB lotteries from www.dlb.lk.

PART 2 - trend model: measures four cues per position over the last 45 days
  (hot numbers, back-to-back pairs, low/high order, hovering range), scores
  every possible combination and keeps the strongest. See "TREND MODEL".

PART 3 - daily learner: each run
  1. merges new draws into dlb_data/<game>_history.csv,
  2. grades earlier tickets (dlb_data/prediction_scores_v2.csv),
  3. learns from each new draw how strong each cue should be for that lottery
     (dlb_data/learning_state_v2.json),
  4. compares its own recommendations with the actual result, finds which cues
     the right numbers came from, and fine-tunes the next recommendation,
  5. prints the trends and tickets, and logs the tickets
     (dlb_data/predictions_v2.csv).

Keep the dlb_data folder between runs: it is the learner's memory. The _v2
files are separate from the old algorithm's, so results are not mixed.

Honest note: the tickets follow the trends of the last 45 days, but DLB draws
are random and past trends do not make a number more likely. "Skill vs random"
and --backtest show how the method really does. Expect ticket matches close to
random, and skill slightly below 0, because the cues are kept switched on even
when they do not predict.
"""

import json
import os
import re
import sys
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime, timedelta
from math import comb
from typing import Dict, List, Optional, Tuple
from urllib.parse import urljoin

import numpy as np
import pandas as pd
import requests


# =====================================================================
# PART 1 - scraper and parser
# =====================================================================

BASE_URL = "https://www.dlb.lk/"
RESULTS_URL = urljoin(BASE_URL, "result/pagination_re")
HOME_URL = BASE_URL

ZODIACS = [
    "ARIES",
    "TAURUS",
    "GEMINI",
    "CANCER",
    "LEO",
    "VIRGO",
    "LIBRA",
    "SCORPIO",
    "SAGITTARIUS",
    "CAPRICORN",
    "AQUARIUS",
    "PISCES",
]

# Includes the spellings DLB uses in its zodiac image file names
# (e.g. front_img/1483600158wushaba.png, ...sinha.png, ...danu.png).
SINHALA_ZODIAC_MAP = {
    "mesha": "ARIES",
    "vrishabha": "TAURUS",
    "wushaba": "TAURUS",
    "vushaba": "TAURUS",
    "mithuna": "GEMINI",
    "kataka": "CANCER",
    "simha": "LEO",
    "sinha": "LEO",
    "kanya": "VIRGO",
    "thula": "LIBRA",
    "tula": "LIBRA",
    "vrishchika": "SCORPIO",
    "vushchika": "SCORPIO",
    "wushchika": "SCORPIO",
    "dhanu": "SAGITTARIUS",
    "danu": "SAGITTARIUS",
    "makara": "CAPRICORN",
    "kumbha": "AQUARIUS",
    "kumba": "AQUARIUS",
    "meena": "PISCES",
}

LETTERS = list("ABCDEFGHIJKLMNOPQRSTUVWXYZ")

MONTH_MAP = {
    "jan": "01",
    "feb": "02",
    "mar": "03",
    "apr": "04",
    "may": "05",
    "jun": "06",
    "jul": "07",
    "aug": "08",
    "sep": "09",
    "oct": "10",
    "nov": "11",
    "dec": "12",
}

# key: (Display Name, candidate_lottery_ids, pick_count, max_ball, bonus_type)
# Lottery IDs verified against the hidden resultID<id> inputs on
# https://www.dlb.lk/result/en (Dec 2026):
#   1 Shanida, 2 Lagna Wasana, 3 Super Ball, 11 Ada Kotipathi, 12 Kapruka,
#   13 Sasiri, 17 Supiri Dhana Sampatha, 18 Jaya Sampatha, 19 Waasi
# max_ball = highest number seen in ~480 draws per game (Jul 2025-Dec 2026):
#   Shanida 80, Lagna 62, Sasiri 50, Ada Kotipathi 76, Super Ball 80,
#   Kapruka 75 (+ super number 1-40)
GAMES: Dict[str, Tuple[str, List[int], int, int, str]] = {
    "shanida_wasana": ("Shanida Wasana", [1], 4, 80, "letter"),
    "lagna_wasana": ("Lagna Wasana", [2], 4, 62, "zodiac"),
    "sasiri": ("Sasiri", [13], 3, 50, "none"),
    "ada_kotipathi": ("Ada Kotipathi", [11], 4, 76, "letter"),
    # Digit game: letter + 6 positional digits 0-9 (repeats allowed)
    "dhana_sampatha": ("Supiri Dhana Sampatha", [17], 6, 9, "letter"),
    "super_ball": ("Super Ball", [3], 4, 80, "letter"),
    # Digit game: letter + 4 positional digits 0-9 (repeats allowed)
    "jaya_sampatha": ("Jaya Sampatha", [18], 4, 9, "letter"),
    "kapruka": ("Kapruka", [12], 4, 75, "kapruka"),
}

# Games whose "balls" are positional digits 0-9 that may repeat.
DIGIT_GAMES = {"dhana_sampatha", "jaya_sampatha"}

# Official prize tables in Rs. Source: https://www.dlb.lk/lottery/en
# (December 2026). Jackpots are starting amounts; the real ones can be higher.
#
# Sequence games: digits must be right in an unbroken run from the first digit
# ("first") or from the last digit ("last"). Other right digits win nothing.
SEQUENCE_PRIZES: Dict[str, Dict] = {
    "dhana_sampatha": {
        "first": {1: 40, 2: 120, 3: 200, 4: 2_000, 5: 100_000},
        "last": {1: 40, 2: 200, 3: 2_000, 4: 20_000, 5: 100_000},
        "all": 2_500_000,
        "all_letter": 20_000_000,
        "any_order": 500,
        "letter": 40,
    },
    # Only runs from the last digit pay, from 2 digits up.
    "jaya_sampatha": {
        "first": {},
        "last": {2: 1_000, 3: 4_000},
        "all": 50_000,
        "all_letter": 250_000,
        "letter": 80,
    },
}
# Number games: how many main numbers are right, in any position. "bonus" is
# with the letter or star sign as well (0 = letter or sign only).
_FOUR_NUMBERS = {1: 40, 2: 200, 3: 4_000, 4: 2_000_000}
_FOUR_NUMBERS_LETTER = {0: 40, 1: 200, 2: 2_000, 3: 200_000, 4: 50_000_000}
NUMBER_PRIZES: Dict[str, Dict] = {
    "ada_kotipathi": {"numbers": _FOUR_NUMBERS, "bonus": _FOUR_NUMBERS_LETTER},
    "shanida_wasana": {"numbers": _FOUR_NUMBERS, "bonus": _FOUR_NUMBERS_LETTER},
    "super_ball": {"numbers": _FOUR_NUMBERS, "bonus": _FOUR_NUMBERS_LETTER},
    "lagna_wasana": {
        "numbers": {1: 40, 2: 200, 3: 2_000, 4: 1_000_000},
        "bonus": {0: 40, 1: 120, 2: 400, 3: 20_000, 4: 3_000_000},
    },
    "sasiri": {"numbers": {1: 40, 2: 400, 3: 200_000}, "bonus": {}},
    "kapruka": {
        "numbers": _FOUR_NUMBERS,
        "bonus": {**_FOUR_NUMBERS_LETTER, 4: 10_000_000},
        "super": 40,
        "all_super": 10_000_000,
        "all_letter_super": 150_000_000,
    },
}

TICKET_PRICE = 40  # Rs., normal draws

# Tickets suggested per game. Lagna Wasana gets one per star sign: with all 12
# signs covered, one ticket always has the right sign.
DEFAULT_TICKETS = 10
TICKETS_PER_GAME = {"lagna_wasana": 12}


def ticket_count(game: str) -> int:
  return TICKETS_PER_GAME.get(game, DEFAULT_TICKETS)


GAME_SLUGS: Dict[str, List[str]] = {
    "shanida_wasana": ["shanida-wasana", "shanida"],
    "lagna_wasana": ["lagna-wasana", "lagna"],
    "sasiri": ["sasiri"],
    "ada_kotipathi": ["ada-kotipathi"],
    "dhana_sampatha": [
        "supiri-dhana-sampatha",
        "dhana-sampatha",
        "supiri-dhana",
    ],
    "super_ball": ["super-ball"],
    "jaya_sampatha": ["jaya-sampatha"],
    "kapruka": ["kapruka", "kotipathi-kapruka"],
}

GAME_TITLE_KEYWORDS: Dict[str, List[str]] = {
    "shanida_wasana": ["shanida"],
    "lagna_wasana": ["lagna"],
    "sasiri": ["sasiri"],
    "ada_kotipathi": ["kotipathi", "ada kotipathi"],
    "dhana_sampatha": ["dhana sampatha", "supiri dhana"],
    "super_ball": ["super ball", "superball"],
    "jaya_sampatha": ["jaya sampatha", "jayasampatha"],
    "kapruka": ["kapruka"],
}


def _atomic_write_text(path: str, text: str) -> None:
  """Write a file so that an interrupted write never leaves it half-written.

  The text goes to a temporary file in the same folder, which then replaces
  the original in one step (os.replace).
  """
  tmp = f"{path}.tmp"
  with open(tmp, "w", encoding="utf-8") as f:
    f.write(text)
    f.flush()
    os.fsync(f.fileno())
  os.replace(tmp, path)


def _atomic_write_csv(df: pd.DataFrame, path: str) -> None:
  _atomic_write_text(path, df.to_csv(index=False))


def _validate_nums(
    raw: List[int], pick_count: int, max_ball: int, digit_mode: bool
) -> Optional[List[int]]:
  """Return the first pick_count numbers, or None if the row is bad.

  The first pick_count values are the main numbers; anything after them
  (such as Kapruka's super number) is not a main number. They are taken first
  and then range-checked. Filtering out-of-range values before slicing would
  let a later value, such as the super number, slide in as a main number.
  """
  if len(raw) < pick_count:
    return None
  nums = list(raw[:pick_count])
  lo, hi = (0, 9) if digit_mode else (1, max_ball)
  out_of_range = [n for n in nums if not lo <= n <= hi]
  if out_of_range:
    print(
        f"  [warn] skipped a draw with number(s) {out_of_range} outside"
        f" {lo}-{hi}: {nums}. If DLB changed the range, update max_ball in"
        " GAMES."
    )
    return None
  if digit_mode:
    return nums
  if len(set(nums)) != pick_count:
    return None
  if pick_count >= 4 and max_ball >= 70 and max(nums) <= 9:
    return None
  return nums


def _normalize_date(date_str: str) -> Optional[str]:
  if not date_str:
    return None
  s = re.sub(r"\s+", " ", str(date_str).strip())

  m_mon = re.search(r"\b(\d{4})[-/]([A-Za-z]{3,9})[-/](\d{1,2})\b", s)
  if m_mon:
    yr = m_mon.group(1)
    mon_key = m_mon.group(2)[:3].lower()
    day = int(m_mon.group(3))
    if mon_key in MONTH_MAP:
      return f"{yr}-{MONTH_MAP[mon_key]}-{day:02d}"

  for fmt in (
      "%Y-%m-%d",
      "%d/%m/%Y",
      "%d-%m-%Y",
      "%m/%d/%Y",
      "%B %d, %Y",
      "%b %d, %Y",
  ):
    try:
      return datetime.strptime(s[:19], fmt).strftime("%Y-%m-%d")
    except ValueError:
      continue

  m = re.search(r"(\d{4}-\d{2}-\d{2})", s)
  if m:
    return m.group(1)
  return None


def _discover_result_ids_by_lottery(
    html_text: str, candidate_ids: List[int]
) -> Dict[int, str]:
  found: Dict[int, str] = {}
  for cid in candidate_ids:
    m_inp = re.search(
        rf'id=["\']resultID{cid}["\'][^>]*value=["\']([^"\']*)["\']',
        html_text,
        re.I,
    )
    if m_inp and m_inp.group(1).strip():
      found[cid] = m_inp.group(1).strip()
      continue
    m_inp_rev = re.search(
        rf'value=["\']([^"\']*)["\'][^>]*id=["\']resultID{cid}["\']',
        html_text,
        re.I,
    )
    if m_inp_rev and m_inp_rev.group(1).strip():
      found[cid] = m_inp_rev.group(1).strip()
      continue
    m_pag = re.search(
        rf"paginate\(\s*\d+\s*,\s*['\"]?([^,'\"\s]+)['\"]?\s*,\s*['\"]?{cid}['\"]?\s*\)",
        html_text,
        re.I,
    )
    if m_pag and m_pag.group(1).strip():
      found[cid] = m_pag.group(1).strip()
  return found


def _discover_scoped_endpoint(
    html_text: str, game_key: str, candidate_ids: List[int]
) -> Optional[Tuple[int, str]]:
  by_id = _discover_result_ids_by_lottery(html_text, candidate_ids)
  for cid in candidate_ids:
    if cid in by_id:
      return cid, by_id[cid]

  keywords = GAME_TITLE_KEYWORDS[game_key]
  lower_html = html_text.lower()
  for kw in keywords:
    for pos_m in re.finditer(re.escape(kw), lower_html):
      window = html_text[
          max(0, pos_m.start() - 400) : min(len(html_text), pos_m.end() + 1400)
      ]
      m_pag = re.search(
          r"paginate\(\s*\d+\s*,\s*['\"]?(\d+)['\"]?\s*,\s*['\"]?(\d+)['\"]?\s*\)",
          window,
          re.I,
      )
      if m_pag:
        lid_found = int(m_pag.group(2))
        if lid_found in candidate_ids:
          return lid_found, m_pag.group(1).strip()
  return None


def _extract_img_tokens(html_fragment: str) -> Tuple[List[str], List[int]]:
  tokens: List[str] = []
  nums: List[int] = []
  for img_tag in re.findall(r"<img\b[^>]*>", html_fragment, flags=re.I):
    for attr_name in ("alt", "title", "src", "data-num", "data-value"):
      m_attr = re.search(
          rf'\b{attr_name}=["\']([^"\']+)["\']', img_tag, flags=re.I
      )
      if m_attr:
        val_str = m_attr.group(1).strip()
        base = os.path.splitext(os.path.basename(val_str))[0]
        tokens.append(base)
        for d_str in re.findall(r"(?<!\d)(\d{1,2})(?!\d)", base):
          nums.append(int(d_str))
  return tokens, nums


def _parse_draw_row(
    tr_html: str,
    game_key: str,
    pick_count: int,
    max_ball: int,
    bonus_type: str,
    kapruka_super_max: int = 40,
) -> Tuple[Optional[Dict], Optional[str]]:
  digit_mode = game_key in DIGIT_GAMES
  tds = re.findall(r"<td\b[^>]*>(.*?)</td>", tr_html, flags=re.I | re.S)
  if not tds:
    tds = [tr_html]

  draw_date: Optional[str] = None
  header_cell_idx = 0
  for idx, td_html in enumerate(tds):
    txt = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", td_html)).strip()
    d_norm = _normalize_date(txt)
    if d_norm:
      draw_date = d_norm
      header_cell_idx = idx
      break

  if not draw_date:
    return None, None

  header_text = re.sub(
      r"\s+", " ", re.sub(r"<[^>]+>", " ", tds[header_cell_idx])
  ).strip()
  no_date = re.sub(r"\b\d{4}[-/][A-Za-z0-9]{1,9}[-/]\d{1,2}\b", " ", header_text)
  no_date = re.sub(
      r"\b\d{1,2}[-/]\d{1,2}[-/]\d{4}\b|\b(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\s+\d{1,2},?\s+\d{4}\b",
      " ",
      no_date,
      flags=re.I,
  )
  draw_match = re.search(r"\b(\d{1,6})\b", no_date)
  if not draw_match:
    return None, draw_date
  draw_no = int(draw_match.group(1))
  if draw_no <= 0:
    return None, draw_date

  body_cells = [td for i, td in enumerate(tds) if i != header_cell_idx]
  body_after_header = " ".join(body_cells) if body_cells else tr_html

  res_ul_blocks = re.findall(
      r"<ul\b[^>]*class=[\"'][^\"']*res_(?:allnum(?:ber)?|number|bonus|letter)[^\"']*[\"'][^>]*>(.*?)</ul>",
      body_after_header,
      flags=re.I | re.S,
  )
  ball_scope_html = (
      "\n".join(res_ul_blocks) if res_ul_blocks else body_after_header
  )

  all_lis = re.findall(
      r"<li([^>]*)>(.*?)</li>", ball_scope_html, flags=re.I | re.S
  )
  main_li_nums: List[int] = []
  super_li_nums: List[int] = []
  li_tokens: List[str] = []

  for attrs, inner in all_lis:
    attrs_l = attrs.lower()
    clean_txt = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", inner)).strip()
    if clean_txt:
      li_tokens.append(clean_txt)
    img_toks, img_nums = _extract_img_tokens(inner)
    li_tokens.extend(img_toks)

    digs = re.findall(r"(?<!\d)(\d{1,2})(?!\d)", clean_txt)
    nums_from_item = [int(x) for x in digs] if digs else img_nums
    for val in nums_from_item:
      if "sup" in attrs_l or "bonus" in attrs_l or "sp" in attrs_l:
        super_li_nums.append(val)
      else:
        main_li_nums.append(val)

  body_tokens = [
      re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", tok)).strip()
      for tok in re.findall(
          r"<(?:span|div|li|b|strong|td)[^>]*>(.*?)</(?:span|div|li|b|strong|td)>",
          body_after_header,
          flags=re.I | re.S,
      )
  ]
  extra_img_toks, extra_img_nums = _extract_img_tokens(body_after_header)
  all_tokens = (
      li_tokens
      + [bt for bt in body_tokens if bt and len(bt) <= 25]
      + extra_img_toks
  )
  joined_tokens = " ".join(all_tokens)

  if main_li_nums:
    raw_source = main_li_nums
  elif extra_img_nums:
    raw_source = extra_img_nums
  else:
    plain_body = re.sub(r"<[^>]+>", " ", body_after_header)
    raw_source = [
        int(x) for x in re.findall(r"(?<!\d)\d{1,2}(?!\d)", plain_body)
    ]

  nums = _validate_nums(raw_source, pick_count, max_ball, digit_mode)
  if nums is None:
    return None, draw_date

  bonus = ""
  if bonus_type == "zodiac":
    upper_all = (tr_html + " " + joined_tokens).upper()
    z_match = re.search(r"\b(" + "|".join(ZODIACS) + r")\b", upper_all)
    if z_match:
      bonus = z_match.group(1)
    else:
      lower_tokens = joined_tokens.lower()
      for sk, eng in SINHALA_ZODIAC_MAP.items():
        if sk in lower_tokens:
          bonus = eng
          break
  elif bonus_type == "letter":
    for tok in all_tokens:
      m_let = re.fullmatch(r"([A-Z])", tok.strip().upper())
      if m_let:
        bonus = m_let.group(1)
        break
  elif bonus_type == "kapruka":
    letter_part = ""
    super_part: Optional[int] = (
        super_li_nums[0]
        if (super_li_nums and 1 <= super_li_nums[0] <= kapruka_super_max)
        else None
    )
    for tok in all_tokens:
      t_clean = tok.strip().upper()
      m_pair = re.search(r"\b([A-Z])[-–](\d{1,2})\b", t_clean)
      if m_pair:
        letter_part = m_pair.group(1)
        s_val = int(m_pair.group(2))
        if 1 <= s_val <= kapruka_super_max:
          super_part = s_val
        break
      if re.fullmatch(r"[A-Z]", t_clean) and not letter_part:
        letter_part = t_clean

    # Kapruka history rows list the super number as a 5th res_number <li>.
    if super_part is None and len(raw_source) >= pick_count + 1:
      cand_sup = raw_source[pick_count]
      if 1 <= cand_sup <= kapruka_super_max:
        super_part = cand_sup

    if (
        letter_part
        and super_part is not None
        and 1 <= super_part <= kapruka_super_max
    ):
      bonus = f"{letter_part}-{super_part:02d}"
    elif letter_part:
      bonus = letter_part

  return (
      {
          "game": game_key,
          "draw_no": draw_no,
          "date": draw_date,
          "bonus": bonus,
          "nums": nums,
          "sum": int(sum(nums)),
          "raw_nums": raw_source,
      },
      draw_date,
  )


def _extract_rows_from_html(
    html_text: str,
    game_key: str,
    pick_count: int,
    max_ball: int,
    bonus_type: str,
    kapruka_super_max: int,
    cutoff_dt: str,
) -> Tuple[List[Dict], int, Optional[str]]:
  raw_tr_parts = re.split(r"<tr\b[^>]*>", html_text, flags=re.I)
  tr_blocks = [
      re.sub(r"</tr>.*$", "", part, flags=re.I | re.S)
      for part in raw_tr_parts[1:]
      if part.strip()
  ]
  parsed_rows: List[Dict] = []
  oldest_date: Optional[str] = None
  for tr in tr_blocks:
    row, r_date = _parse_draw_row(
        tr,
        game_key=game_key,
        pick_count=pick_count,
        max_ball=max_ball,
        bonus_type=bonus_type,
        kapruka_super_max=kapruka_super_max,
    )
    if r_date is not None:
      if oldest_date is None or r_date < oldest_date:
        oldest_date = r_date
    if row and row["date"] >= cutoff_dt:
      parsed_rows.append(row)

  return parsed_rows, len(tr_blocks), oldest_date


_MAIN_PAGE_CACHE: Dict[str, str] = {}


def _get_main_page(sess: requests.Session) -> str:
  """Fetch https://www.dlb.lk/result/en once per run and reuse it.

  run_daily and run_all_8 clear the cache at the start of each run, so a
  long-running process (such as a Colab session) never reuses an old page.
  """
  if "html" not in _MAIN_PAGE_CACHE:
    try:
      r = sess.get(urljoin(BASE_URL, "result/en"), timeout=15)
      _MAIN_PAGE_CACHE["html"] = r.text if r.ok else ""
    except requests.RequestException:
      _MAIN_PAGE_CACHE["html"] = ""
  return _MAIN_PAGE_CACHE["html"]


def _parse_latest_from_main(
    html_text: str,
    lottery_id: int,
    game_key: str,
    pick_count: int,
    max_ball: int,
    bonus_type: str,
    kapruka_super_max: int,
) -> Optional[Dict]:
  """Parse the latest draw that the main results page shows for one lottery.

  The history endpoint (pagination_re) starts at the previous draw, so the
  newest draw is only on result/en, in a block like:
    <div class="... lot_main_result">
      <h2 class="lot_m_re_heading">Shanida</h2>
      <h3 class="lot_m_re_date">Draw Number - 5537 | 2026-Dec-15 Tuesday</h3>
      <ul class="result_detail_result"> <li><h6>H</h6></li> <li>..13..</li> ...
    ... <input type="hidden" id="resultID1" value="19498">
  It is rebuilt as a history-style row and passed to _parse_draw_row.
  """
  m_inp = re.search(rf'id=["\']resultID{lottery_id}["\']', html_text, re.I)
  if not m_inp:
    return None
  # Search only inside this lottery's own tab. Searching back for the nearest
  # result block could otherwise reach the previous tab's result when this
  # lottery has none.
  tab_start = html_text.rfind('role="tabpanel"', 0, m_inp.start())
  if tab_start < 0:
    return None
  block = html_text[tab_start : m_inp.start()]
  if "lot_main_result" not in block:
    return None
  m_title = re.search(
      r'class=["\']lot_m_re_heading["\'][^>]*>(.*?)</h2>', block, re.I | re.S
  )
  title = (
      re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", m_title.group(1))).strip()
      if m_title
      else ""
  ).lower()
  if not any(kw in title for kw in GAME_TITLE_KEYWORDS[game_key]):
    return None

  m_head = re.search(
      r'class=["\']lot_m_re_date["\'][^>]*>(.*?)</h3>', block, re.I | re.S
  )
  m_ul = re.search(
      r'<ul\b[^>]*class=["\'][^"\']*result_detail_result[^"\']*["\'][^>]*>(.*?)</ul>',
      block,
      re.I | re.S,
  )
  if not m_head or not m_ul:
    return None
  header = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", m_head.group(1))).strip()
  header = re.sub(r"Draw\s+Number\s*-?", " ", header, flags=re.I)
  # Drop modal pop-ups (special-draw banners) so only the result items remain.
  ul_inner = re.sub(
      r'<div\b[^>]*class=["\'][^"\']*modal.*$', "", m_ul.group(1),
      flags=re.I | re.S,
  )
  pseudo_row = (
      f"<td>{header}</td>"
      f'<td><ul class="res_allnumber">{ul_inner}</ul></td>'
  )
  row, _ = _parse_draw_row(
      pseudo_row,
      game_key=game_key,
      pick_count=pick_count,
      max_ball=max_ball,
      bonus_type=bonus_type,
      kapruka_super_max=kapruka_super_max,
  )
  return row


def fetch_l45_draws_for_game(
    game_key: str,
    days: int = 45,
    pages: int = 12,
    kapruka_super_max: int = 40,
    debug: bool = False,
) -> List[Dict]:
  _, candidate_ids, pick_count, max_ball, bonus_type = GAMES[game_key]
  slugs = GAME_SLUGS.get(game_key, [game_key.replace("_", "-")])
  sess = requests.Session()
  sess.headers.update({
      "User-Agent": (
          "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
          "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
      ),
      "Referer": urljoin(BASE_URL, "result/en"),
      "X-Requested-With": "XMLHttpRequest",
  })

  cutoff_dt = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d")
  parsed_map: Dict[int, Dict] = {}
  discovered_rids: Dict[int, str] = {}

  probe_urls: List[str] = []
  for cid in candidate_ids:
    probe_urls.append(urljoin(BASE_URL, f"result/{cid}/"))
  for sl in slugs:
    probe_urls.append(urljoin(BASE_URL, f"result/{sl}/"))
    probe_urls.append(urljoin(BASE_URL, f"result/{sl}/en"))

  for p_url in probe_urls:
    try:
      r_page = sess.get(p_url, timeout=15)
      if not r_page.ok or not r_page.text.strip():
        continue
      discovered_rids.update(
          _discover_result_ids_by_lottery(r_page.text, candidate_ids)
      )
      hit = _discover_scoped_endpoint(r_page.text, game_key, candidate_ids)
      if hit and hit[0] not in discovered_rids:
        discovered_rids[hit[0]] = hit[1]

      page_rows, _, _ = _extract_rows_from_html(
          r_page.text,
          game_key=game_key,
          pick_count=pick_count,
          max_ball=max_ball,
          bonus_type=bonus_type,
          kapruka_super_max=kapruka_super_max,
          cutoff_dt=cutoff_dt,
      )
      for row in page_rows:
        parsed_map[row["draw_no"]] = row
    except requests.RequestException:
      pass

  main_html = _get_main_page(sess)
  if main_html:
    discovered_rids.update(
        _discover_result_ids_by_lottery(main_html, candidate_ids)
    )
    hit = _discover_scoped_endpoint(main_html, game_key, candidate_ids)
    if hit and hit[0] not in discovered_rids:
      discovered_rids[hit[0]] = hit[1]

    # Latest draw: only shown on the main page, not in pagination_re.
    for cid in candidate_ids:
      latest = _parse_latest_from_main(
          main_html,
          lottery_id=cid,
          game_key=game_key,
          pick_count=pick_count,
          max_ball=max_ball,
          bonus_type=bonus_type,
          kapruka_super_max=kapruka_super_max,
      )
      if latest and latest["date"] >= cutoff_dt:
        parsed_map[latest["draw_no"]] = latest
        if debug:
          print(
              f"  [debug] {game_key} latest from main page:"
              f" #{latest['draw_no']} {latest['date']} {latest['bonus']}"
              f" {latest['nums']}"
          )
        break

  id_pairs_to_try: List[Tuple[int, str]] = []
  for cid in candidate_ids:
    if cid in discovered_rids:
      id_pairs_to_try.append((cid, discovered_rids[cid]))
  for cid in candidate_ids:
    if all(lid != cid for lid, _ in id_pairs_to_try):
      id_pairs_to_try.append((cid, ""))

  page_indices = list(range(0, pages)) if pages > 0 else [0, 1]

  for lid_try, rid_try in id_pairs_to_try:
    for page_idx in page_indices:
      payload = {
          "pageId": str(page_idx),
          "resultID": rid_try,
          "lotteryID": str(lid_try),
      }
      try:
        resp = sess.post(RESULTS_URL, data=payload, timeout=15)
        if not resp.ok or not resp.text.strip():
          break

        if not rid_try:
          scoped_hit = _discover_scoped_endpoint(
              resp.text, game_key, candidate_ids
          )
          if scoped_hit and scoped_hit[0] == lid_try:
            rid_try = scoped_hit[1]
            discovered_rids[lid_try] = rid_try

        page_rows, tr_cnt, oldest_on_page = _extract_rows_from_html(
            resp.text,
            game_key=game_key,
            pick_count=pick_count,
            max_ball=max_ball,
            bonus_type=bonus_type,
            kapruka_super_max=kapruka_super_max,
            cutoff_dt=cutoff_dt,
        )
        for row in page_rows:
          parsed_map[row["draw_no"]] = row

        if debug:
          print(
              f"  [debug] {game_key} lid={lid_try} page={page_idx}"
              f" rows={tr_cnt} parsed={len(page_rows)} oldest={oldest_on_page}"
          )

        if tr_cnt == 0 or (
            page_idx == 0 and oldest_on_page is None and not page_rows
        ):
          break
        if oldest_on_page is not None and oldest_on_page < cutoff_dt:
          break
      except requests.RequestException:
        break

  return sorted(parsed_map.values(), key=lambda r: (r["date"], r["draw_no"]))


def _extract_csv_nums_str(row_obj: pd.Series) -> str:
  if "nums" in row_obj and pd.notna(row_obj["nums"]):
    return str(row_obj["nums"])
  if "numbers" in row_obj and pd.notna(row_obj["numbers"]):
    return str(row_obj["numbers"])
  ball_cols = [
      c
      for c in row_obj.index
      if re.fullmatch(r"(?:n|ball|num)_?\d+", str(c), re.I)
  ]
  vals = [
      int(row_obj[c])
      for c in sorted(ball_cols)
      if pd.notna(row_obj[c]) and str(row_obj[c]).strip().isdigit()
  ]
  return ",".join(f"{v:02d}" for v in vals)


def load_l45_window(
    data_dir: str,
    game_key: str,
    days: int = 45,
    pages: int = 12,
    kapruka_super_max: int = 40,
    reset_cache: bool = False,
    debug: bool = False,
) -> Tuple[List[Dict], int]:
  _, _, pick_count, max_ball, _ = GAMES[game_key]
  digit_mode = game_key in DIGIT_GAMES
  os.makedirs(data_dir, exist_ok=True)
  csv_path = os.path.join(data_dir, f"{game_key}_results.csv")
  cutoff_dt = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d")

  live_rows = fetch_l45_draws_for_game(
      game_key=game_key,
      days=days,
      pages=pages,
      kapruka_super_max=kapruka_super_max,
      debug=debug,
  )
  live_count = len(live_rows)

  by_draw: Dict[int, Dict] = {}

  if not reset_cache and os.path.exists(csv_path):
    df_csv = pd.read_csv(csv_path)
    for _, r in df_csv.iterrows():
      if "draw_no" not in r or pd.isna(r["draw_no"]):
        continue
      d_no = int(r["draw_no"])
      if d_no <= 0:
        continue
      d_str = _normalize_date(str(r.get("date", "")))
      if not d_str or d_str < cutoff_dt:
        continue
      nums_raw = [int(x) for x in re.findall(r"\d+", _extract_csv_nums_str(r))]
      valid_nums = _validate_nums(nums_raw, pick_count, max_ball, digit_mode)
      if valid_nums is None:
        continue
      by_draw[d_no] = {
          "game": game_key,
          "draw_no": d_no,
          "date": d_str,
          "bonus": "" if pd.isna(r.get("bonus")) else str(r.get("bonus")).strip(),
          "nums": valid_nums,
          "sum": int(sum(valid_nums)),
          "raw_nums": nums_raw,
      }

  for row in live_rows:
    if row["date"] >= cutoff_dt and row["draw_no"] > 0:
      by_draw[row["draw_no"]] = row

  l45_draws = sorted(by_draw.values(), key=lambda x: (x["date"], x["draw_no"]))

  all_for_csv = []
  for row in l45_draws:
    all_for_csv.append({
        "draw_no": row["draw_no"],
        "date": row["date"],
        "bonus": row["bonus"],
        "nums": ",".join(f"{n:02d}" for n in row["nums"]),
        "sum": row["sum"],
    })

  if all_for_csv:
    pd.DataFrame(all_for_csv).drop_duplicates(
        subset=["draw_no"], keep="last"
    ).sort_values(by=["date", "draw_no"]).pipe(_atomic_write_csv, csv_path)

  return l45_draws, live_count


def track_kapruka_l45(
    days: int = 45,
    pages: int = 12,
    kapruka_super_max: int = 40,
    reset_cache: bool = False,
    data_dir: str = "dlb_data",
    debug: bool = False,
) -> pd.DataFrame:
  draws, _ = load_l45_window(
      data_dir=data_dir,
      game_key="kapruka",
      days=days,
      pages=pages,
      kapruka_super_max=kapruka_super_max,
      reset_cache=reset_cache,
      debug=debug,
  )
  records = []
  for d in draws:
    records.append({
        "draw_no": d["draw_no"],
        "date": d["date"],
        "bonus": d["bonus"],
        "numbers": " ".join(f"{n:02d}" for n in d["nums"]),
        "sum": d["sum"],
    })
  return pd.DataFrame(records)


# =====================================================================
# TREND MODEL - four cues, each measured per position in the L45 window
# =====================================================================
#
# DLB lists the main numbers from low to high, so "1st number", "2nd
# number", ... are separate positions with their own behaviour. Each cue
# gives a multiplier: how much more (or less) often something happened in the
# window than an even draw would produce at that position. 1.0 = no trend.
#
#   hot    exact numbers that came repeatedly at that position (cue 1)
#   seq    back-to-back neighbours such as 24,25, per slot (cue 2)
#   order  the broad low/high band each position lands in (cue 3)
#   zone   the narrow range a position hovers in lately, e.g. 30-36, plus how
#          often a number from the last draw repeats (cue 4)
#
# score(ticket) = hot^a * seq^b * order^c * zone^d, multiplied over positions.
# The strengths a, b, c, d are learned per lottery. Every possible combination
# is scored and the strongest ones become tickets, using only numbers inside
# each position's usual band (so the 1st number stays low and the last stays
# high). Learning can raise or lower a cue but never switch it off. Nothing is
# random, so the same results always give the same tickets.

CUES = ("hot", "seq", "order", "zone")
HOT_HALF_LIFE = 20.0  # days; newer draws count more
ZONE_HALF_LIFE = 10.0  # days; "where is it hovering lately"
ORDER_WIDTH = 0.10  # band width as a share of the number range
ZONE_WIDTH = 0.04  # about +/-3 on a 1-75 game, i.e. a 30-36 style range
PRIOR_DRAWS = 20.0  # evidence needed before a trend counts fully
SOFTEN = 0.5  # stops one freak result from dominating
MIN_STRENGTH = 0.5  # least a cue counts, before fine-tuning (x0.5 to x2)
BAND_PERCENTILES = (15, 85)  # ticket numbers stay in this L45 band per position
WIDER_BANDS = ((5, 95), (0, 100))  # used only if the usual band runs out


def _recency_weights(
    draws: List[Dict], half_life_days: Optional[float]
) -> np.ndarray:
  """Weight by age (newest = heaviest), rescaled to average 1.0."""
  n = len(draws)
  if n == 0 or not half_life_days:
    return np.ones(n)
  dates = [datetime.strptime(d["date"], "%Y-%m-%d") for d in draws]
  latest = max(dates)
  ages = np.array([(latest - dt).days for dt in dates], dtype=float)
  w = np.power(0.5, ages / float(half_life_days))
  return w * n / w.sum()


def _position_baseline(pick_count: int, n_vals: int, digit_mode: bool):
  """Chance of each value at each position in an even draw."""
  if digit_mode:
    return np.full((pick_count, n_vals), 1.0 / n_vals)
  total = comb(n_vals, pick_count)
  return np.array([
      [
          comb(v, pos) * comb(n_vals - 1 - v, pick_count - 1 - pos) / total
          for v in range(n_vals)
      ]
      for pos in range(pick_count)
  ])


def _ratio(observed, expected_share, n_draws: float):
  """Observed vs expected count, pulled towards 1.0 when evidence is thin."""
  return (observed + PRIOR_DRAWS * expected_share + SOFTEN) / (
      (n_draws + PRIOR_DRAWS) * expected_share + SOFTEN
  )


def measure_cues(
    draws: List[Dict], pick_count: int, max_ball: int, digit_mode: bool
) -> Dict:
  """Log-multipliers for the four cues, from one window of draws."""
  lo = 0 if digit_mode else 1
  n_vals = max_ball - lo + 1
  n = len(draws)
  base = _position_baseline(pick_count, n_vals, digit_mode)
  cues = {
      "lo": lo,
      "n_vals": n_vals,
      "pick_count": pick_count,
      "digit_mode": digit_mode,
      "base": base,
      "hot": np.zeros((pick_count, n_vals)),
      "order": np.zeros((pick_count, n_vals)),
      "zone": np.zeros((pick_count, n_vals)),
      "seq": np.zeros(max(pick_count - 1, 0)),
      "seq_count": np.zeros(max(pick_count - 1, 0), dtype=int),
      "pair_rate": 0.0,
      "band": [(0, n_vals - 1)] * pick_count,
      "wider_bands": [],
      "last": None,  # latest draw, as value indexes
  }
  if n == 0:
    return cues
  draws = sorted(draws, key=lambda r: (r["date"], r["draw_no"]))
  x = np.array([d["nums"] for d in draws], dtype=int) - lo

  cues["last"] = x[-1]
  if not digit_mode:  # digit games are not listed low to high
    cues["band"], *cues["wider_bands"] = [
        [
            tuple(int(v) for v in np.percentile(x[:, p], limits))
            for p in range(pick_count)
        ]
        for limits in (BAND_PERCENTILES, *WIDER_BANDS)
    ]

  def counts(half_life):
    w = _recency_weights(draws, half_life)
    return np.array([
        np.bincount(x[:, p], weights=w, minlength=n_vals)
        for p in range(pick_count)
    ])

  def band(half_life, width):
    grid = np.arange(n_vals)
    kernel = np.exp(
        -0.5 * ((grid[:, None] - grid[None, :]) / (width * n_vals)) ** 2
    )
    return np.log(_ratio(counts(half_life) @ kernel, base @ kernel, n))

  cues["hot"] = np.log(_ratio(counts(HOT_HALF_LIFE), base, n))
  cues["order"] = band(None, ORDER_WIDTH)
  cues["zone"] = band(ZONE_HALF_LIFE, ZONE_WIDTH)

  if pick_count > 1:
    is_next = np.diff(x, axis=1) == 1
    chance = (
        (n_vals - 1) / n_vals**2 if digit_mode else pick_count / n_vals
    )
    cues["seq_count"] = is_next.sum(axis=0)
    cues["seq"] = np.log(_ratio(is_next.sum(axis=0), chance, n))
    cues["pair_rate"] = float(is_next.any(axis=1).mean())

  # Exact repeats of the previous draw: usually rare, so measure how rare and
  # apply that to the numbers of the latest draw.
  if n > 1:
    if digit_mode:
      reps, chance = float((x[1:] == x[:-1]).sum()), pick_count / n_vals
    else:
      reps = float(sum(len(set(a) & set(b)) for a, b in zip(x[1:], x[:-1])))
      chance = pick_count**2 / n_vals
    repeat = float(np.log(_ratio(reps, chance, n - 1)))
    if digit_mode:
      cues["zone"][np.arange(pick_count), x[-1]] += repeat
    else:
      cues["zone"][:, x[-1]] += repeat
  return cues


def _combine(cues: Dict, strengths: Dict[str, float]):
  """(per-position scores, per-slot neighbour bonus) for given strengths."""
  unary = sum(strengths[c] * cues[c] for c in ("hot", "order", "zone"))
  return unary, strengths["seq"] * cues["seq"]


def log_total(cues: Dict, strengths: Dict[str, float]) -> float:
  """Log of the summed score of every possible ticket (exact)."""
  unary, seq = _combine(cues, strengths)
  forward = np.exp(unary[0])
  for pos in range(1, cues["pick_count"]):
    if cues["digit_mode"]:
      reach = np.full(cues["n_vals"], forward.sum())
    else:
      reach = np.concatenate([[0.0], np.cumsum(forward)[:-1]])
    reach[1:] += forward[:-1] * (np.exp(seq[pos - 1]) - 1.0)
    forward = reach * np.exp(unary[pos])
  return float(np.log(forward.sum()))


def skill_score(
    cues: Dict, strengths: Dict[str, float], nums: List[int]
) -> float:
  """Log-probability of the real draw relative to random (0 = random)."""
  unary, seq = _combine(cues, strengths)
  x = np.array(nums) - cues["lo"]
  k = cues["pick_count"]
  score = unary[np.arange(k), x].sum() + seq[np.diff(x) == 1].sum()
  n_tickets = (
      cues["n_vals"] ** k if cues["digit_mode"] else comb(cues["n_vals"], k)
  )
  return float(score - log_total(cues, strengths) + np.log(n_tickets))


_TICKET_CACHE: Dict[Tuple[int, int, bool], np.ndarray] = {}


def _all_tickets(n_vals: int, k: int, digit_mode: bool) -> np.ndarray:
  """Every possible ticket as value indexes, one column per ticket."""
  key = (n_vals, k, digit_mode)
  if key not in _TICKET_CACHE:
    if digit_mode:
      table = np.indices((n_vals,) * k, dtype=np.int16).reshape(k, -1)
    else:
      table = np.arange(n_vals, dtype=np.int16)[None, :]
      for _ in range(k - 1):
        room = n_vals - 1 - table[-1]
        starts = np.repeat(np.cumsum(room) - room, room)
        step = np.arange(int(room.sum())) - starts
        table = np.repeat(table, room, axis=1)
        table = np.vstack([table, (table[-1] + 1 + step).astype(np.int16)])
    _TICKET_CACHE[key] = table
  return _TICKET_CACHE[key]


def _pair_plan(cues: Dict, tickets: int) -> List[int]:
  """How many tickets get a back-to-back pair in each slot.

  The total matches the share of draws with a pair (at least one ticket if
  there was any pair in the window); slots share it by how often they had one.
  """
  seen = cues["seq_count"]
  plan = [0] * len(seen)
  if not len(seen) or seen.sum() == 0:
    return plan
  total = min(tickets, max(1, round(cues["pair_rate"] * tickets)))
  for _ in range(total):
    # Next ticket goes to the slot furthest behind its share.
    plan[int(np.argmax([c / (n + 1) for c, n in zip(seen, plan)]))] += 1
  return plan


def pick_tickets(
    cues: Dict,
    strengths: Dict[str, float],
    tickets: int,
    cover: Tuple[int, ...] = (),
) -> List[List[int]]:
  """The highest-scoring tickets, without repeating numbers.

  - No two tickets share a number. Digit games have only ten digits to share
    out, so there two tickets may match in one position at most.
  - Numbers from the latest draw are left out (digit games: the same digit in
    the same position).
  - Digit games: no digit twice in a row, such as 5 5.
  - cover: digit positions where one right digit wins a prize. There every
    digit is used once per ten tickets, including the latest one, so one of
    the ten always wins.
  Back-to-back pairs such as 24,25 follow the window's trend: the share of
  tickets with a pair matches the share of draws that had one, and the pairs
  sit in the slots (1st-2nd, 2nd-3rd, ...) where they have been landing.
  """
  k, digit_mode = cues["pick_count"], cues["digit_mode"]
  table = _all_tickets(cues["n_vals"], k, digit_mode)
  unary, seq = _combine(cues, strengths)
  score = np.zeros(table.shape[1])
  pairs_in = np.zeros(table.shape[1], dtype=np.int8)  # pairs per ticket
  pair_slot = np.full(table.shape[1], -1, dtype=np.int8)
  allowed = np.ones(table.shape[1], dtype=bool)
  for pos in range(k):
    score += unary[pos][table[pos]]
    if cues["last"] is not None and pos not in cover:
      old = cues["last"][pos] if digit_mode else cues["last"]
      allowed &= ~np.isin(table[pos], old)
    if digit_mode and pos:
      allowed &= table[pos] != table[pos - 1]
    if pos:
      is_next = table[pos] == table[pos - 1] + 1
      score += seq[pos - 1] * is_next
      pairs_in += is_next
      pair_slot[is_next] = pos - 1

  max_shared = 1 if digit_mode else 0
  # Fewest uses per number that still leaves enough numbers to go round.
  use_cap = -(-tickets // (cues["n_vals"] - 1)) if digit_mode else 1
  cover_cap = -(-tickets // cues["n_vals"])
  chosen: List[Tuple[float, List[int]]] = []
  used = np.zeros((k, cues["n_vals"]), dtype=int)

  def within(band) -> np.ndarray:
    ok = np.ones(table.shape[1], dtype=bool)
    for pos, (low, high) in enumerate(band):
      ok &= (table[pos] >= low) & (table[pos] <= high)
    return ok

  def overlap(cand: np.ndarray, t: List[int]) -> np.ndarray:
    """How many numbers each candidate shares with ticket t."""
    if digit_mode:
      return (cand == np.array(t)[:, None]).sum(axis=0)
    member = np.zeros(cues["n_vals"], dtype=np.int8)
    member[t] = 1
    return member[cand].sum(axis=0)

  def usable(cand: np.ndarray, limit: int, cap: int) -> np.ndarray:
    """Candidates that keep every rule against the tickets chosen so far."""
    ok = np.ones(cand.shape[1], dtype=bool)
    for pos in range(k):
      ok &= (used[pos] < (cover_cap if pos in cover else cap))[cand[pos]]
    for _, t in chosen:
      ok &= overlap(cand, t) <= limit
    return ok

  def take(mask: np.ndarray, how_many: int, limit: int, cap: int) -> None:
    """Add up to how_many tickets, strongest first."""
    while how_many > 0:
      pool = np.flatnonzero(mask)
      pool = pool[usable(table[:, pool], limit, cap)]
      if len(pool) > 20000:
        pool = pool[np.argpartition(-score[pool], 20000)[:20000]]
      pool = pool[np.argsort(-score[pool], kind="stable")]
      if not len(pool):
        return
      while how_many > 0 and len(pool):
        t = [int(v) for v in table[:, pool[0]]]
        chosen.append((float(score[pool[0]]), t))
        used[np.arange(k), t] += 1
        how_many -= 1
        pool = pool[usable(table[:, pool], limit, cap)]

  usual = within(cues["band"]) & allowed
  for slot, how_many in enumerate(_pair_plan(cues, tickets)):
    if how_many:
      one_pair_here = (pairs_in == 1) & (pair_slot == slot)
      take(one_pair_here & usual, how_many, max_shared, use_cap)
  no_pair = (pairs_in == 0) & allowed
  take(no_pair & usual, tickets - len(chosen), max_shared, use_cap)
  # Out of numbers: widen the band before letting tickets share numbers.
  for band in cues["wider_bands"]:
    take(no_pair & within(band), tickets - len(chosen), max_shared, use_cap)
  for limit in range(max_shared, k):
    take(allowed, tickets - len(chosen), limit, use_cap + limit)
  chosen.sort(key=lambda c: -c[0])
  return [[v + cues["lo"] for v in t] for _, t in chosen]


# ------------------------------------------------------------------ bonus


def _hot_labels(seen: List[str], labels: List[str], w: np.ndarray) -> List[str]:
  """Labels ranked by recency-weighted hits, hottest first."""
  score = {lab: 0.0 for lab in labels}
  for lab, wi in zip(seen, w):
    if lab in score:
      score[lab] += wi
  return sorted(labels, key=lambda lab: -score[lab])


def _split_kapruka(bonus: str) -> Tuple[str, Optional[int]]:
  m = re.fullmatch(r"([A-Z])-(\d{1,2})", str(bonus))
  return (m.group(1), int(m.group(2))) if m else (str(bonus), None)


def super_number_draws(draws: List[Dict], super_max: int = 40) -> List[Dict]:
  """Kapruka super numbers as a one-number game of their own."""
  out = []
  for d in draws:
    sup = _split_kapruka(d["bonus"])[1]
    if sup is not None and 1 <= sup <= super_max:
      out.append({"date": d["date"], "draw_no": d["draw_no"], "nums": [sup]})
  return out


# Ways to rank the bonus. The learner picks the one whose recommendations have
# matched the actual results best; the first is the default.
LETTER_METHODS = {
    "last 3 weeks": HOT_HALF_LIFE,  # half-life in days; None = all days equal
    "last days": 7.0,
    "whole window": None,
}
SUPER_METHODS = {
    "all cues": ("hot", "order", "zone"),
    "hot numbers": ("hot",),
    "hovering range": ("zone",),
}


def rank_letters(draws: List[Dict], bonus_type: str, method: str) -> List[str]:
  """Letters or star signs, most recommended first."""
  w = _recency_weights(draws, LETTER_METHODS[method])
  labels = ZODIACS if bonus_type == "zodiac" else LETTERS
  seen = [_split_kapruka(str(d["bonus"]).upper())[0] for d in draws]
  return _hot_labels(seen, labels, w)


def rank_supers(draws: List[Dict], super_max: int, method: str) -> List[int]:
  """Kapruka super numbers, most recommended first, without the latest one."""
  cues = measure_cues(super_number_draws(draws, super_max), 1, super_max, False)
  score = sum(cues[c] for c in SUPER_METHODS[method])[0]
  order = [int(v) for v in np.argsort(-score, kind="stable")]
  latest = [] if cues["last"] is None else cues["last"]
  return [v + 1 for v in order if v not in latest]


def pick_bonuses(
    draws: List[Dict],
    bonus_type: str,
    tickets: int,
    super_max: int = 40,
    letter_method: str = "last 3 weeks",
    super_method: str = "all cues",
) -> List[str]:
  """The top letters / zodiacs / super numbers, a different one per ticket."""
  if bonus_type == "none":
    return [""] * tickets
  top = rank_letters(draws, bonus_type, letter_method)
  letters = [top[i % len(top)] for i in range(tickets)]
  if bonus_type != "kapruka":
    return letters
  supers = rank_supers(draws, super_max, super_method)
  return [
      f"{lab}-{supers[i % len(supers)]:02d}" for i, lab in enumerate(letters)
  ]


# ----------------------------------------------------------------- report


def cover_positions(game: str) -> Tuple[int, ...]:
  """Digit positions where a single right digit already wins a prize."""
  table = SEQUENCE_PRIZES.get(game)
  if not table:
    return ()
  ends = (("first", 0), ("last", GAMES[game][2] - 1))
  return tuple(pos for side, pos in ends if 1 in table[side])


def shopping_rules(game: str) -> List[str]:
  """What to look for at the counter, where tickets are already printed."""
  bonus_type = GAMES[game][4]
  if game == "dhana_sampatha":
    n, rule = 10, "10 different FIRST digits (0 to 9)"
  elif bonus_type == "zodiac":
    n, rule = len(ZODIACS), f"{len(ZODIACS)} different star signs"
  else:
    n = 0
    if game == "jaya_sampatha":
      rule = "a different letter and different last 2 digits on each"
    else:
      rule = "no number on more than one ticket"
      if bonus_type != "none":
        rule += ", all letters different"
      if bonus_type == "kapruka":
        rule += ",\nall super numbers different"
  lines = ["Can't find these exact tickets? Choose tickets for this draw with:"]
  lines += [f"  {part}" for part in rule.split("\n")]
  if n:
    lines.append(
        f"{n} such tickets always win at least one prize, but it may be only"
    )
    lines.append(
        f"Rs. 40. They cost Rs. {n * TICKET_PRICE}, so this is not a profit."
    )
  return lines


def _hot_zone(draws: List[Dict], pos: int, cues: Dict) -> Tuple[int, int]:
  """The narrow range, inside the usual band, that is most active lately."""
  width = max(2, round(2 * ZONE_WIDTH * cues["n_vals"]) + 1)
  w = _recency_weights(draws, ZONE_HALF_LIFE)
  c = np.bincount(
      [d["nums"][pos] - cues["lo"] for d in draws],
      weights=w,
      minlength=cues["n_vals"],
  )
  ones = np.ones(width)
  excess = np.convolve(c - len(draws) * cues["base"][pos], ones, "valid")
  first, last = cues["band"][pos]
  last = max(first, min(last - width + 1, len(excess) - 1))
  first = min(first, last)
  start = first + int(np.argmax(excess[first : last + 1])) + cues["lo"]
  return start, start + width - 1


def hot_items(draws: List[Dict], game: str) -> List[Dict]:
  """Hits for every number, letter, star sign and super number in one game.

  One dict per group: its name, the normal number of hits per item in an even
  draw, and (label, hits, last date) rows, most hits first. Equal hits are
  ordered by the most recent. Numbers count in any position.
  """
  _, _, pick_count, max_ball, bonus_type = GAMES[game]
  digit_mode = game in DIGIT_GAMES
  n = len(draws)

  def group(name, seen, n_items, hits_per_draw=1):
    """seen: (label, date) for every hit."""
    hits = Counter(label for label, _ in seen)
    last = {}
    for label, date in seen:
      last[label] = max(date, last.get(label, ""))
    rows = sorted(hits, key=str)
    rows.sort(key=lambda lab: (hits[lab], last[lab]), reverse=True)
    return {
        "group": name,
        "normal": n * hits_per_draw / n_items,
        "rows": [(lab, hits[lab], last[lab]) for lab in rows],
    }

  numbers = [
      (str(v) if digit_mode else f"{v:02d}", d["date"])
      for d in draws
      for v in d["nums"]
  ]
  n_vals = 10 if digit_mode else max_ball
  groups = [
      group("digits" if digit_mode else "numbers", numbers, n_vals, pick_count)
  ]
  if bonus_type == "none":
    return groups
  labels = ZODIACS if bonus_type == "zodiac" else LETTERS
  bonus = [
      (_split_kapruka(str(d["bonus"]).upper())[0], d["date"]) for d in draws
  ]
  groups.append(
      group(
          "star signs" if bonus_type == "zodiac" else "letters",
          [b for b in bonus if b[0] in labels],
          len(labels),
      )
  )
  if bonus_type == "kapruka":
    supers = [
        (f"{d['nums'][0]:02d}", d["date"]) for d in super_number_draws(draws)
    ]
    groups.append(group("super numbers", supers, 40))
  return groups


# --------------------------------------------------------------- printout

# Plain ASCII boxes, so the layout also works where colours do not (such as the
# VS Code Code Runner output panel) and on Windows with older encodings.
LINE_WIDTH = 66
HOT_TOP = 12  # most items shown in each hot box
COLOURS = {
    "title": "1;97;44",
    "section": "1",
    "numbers": "1;36",
    "digits": "1;36",
    "letters": "1;33",
    "star signs": "1;35",
    "super numbers": "1;32",
    "ticket": "1",
    "note": "2",
}


def _colour_on() -> bool:
  """Colours only on a real terminal; NO_COLOR switches them off."""
  if os.environ.get("NO_COLOR") or not sys.stdout.isatty():
    return False
  if os.name == "nt":
    os.system("")  # turns on colour codes in the Windows console
  return True


def _paint(text: str, style: str, colour: bool) -> str:
  return f"\033[{COLOURS[style]}m{text}\033[0m" if colour else text


def hot_boxes(draws: List[Dict], game: str, colour: bool = False) -> List[str]:
  """One separate box per hot list: items above normal, hottest first."""
  inner = LINE_WIDTH - 6
  lines = []
  for g in hot_items(draws, game):
    hot = [r for r in g["rows"] if r[1] > g["normal"]][:HOT_TOP]
    cells = [f"{lab} x{hits}" for lab, hits, _ in hot] or ["none"]
    width = max(len(c) for c in cells) + 3
    per_row = max(1, min(6, inner // width))
    head = f"- HOT {g['group'].upper()} (normal: {g['normal']:.1f} times each) "
    lines.append("  +" + _paint(head, g["group"], colour)
                 + "-" * (inner + 2 - len(head)) + "+")
    for i in range(0, len(cells), per_row):
      row = "".join(c.ljust(width) for c in cells[i : i + per_row])
      lines.append(
          "  |  " + _paint(row.ljust(inner), g["group"], colour) + "|"
      )
    lines.append("  +" + "-" * (inner + 2) + "+")
  return lines


def print_game(
    game: str,
    draws: List[Dict],
    cues: Dict,
    combos: List[Dict],
    notes: List[str],
    review: Optional[List[str]] = None,
) -> None:
  """Print one lottery: hot boxes, trends, last results, tickets, notes."""
  name, bonus_type = GAMES[game][0], GAMES[game][4]
  colour = _colour_on()
  target = draws[-1]["draw_no"] + 1
  title = f"  {name.upper()}  |  draw #{target}  |  last {len(draws)} draws"
  print("\n" + "=" * LINE_WIDTH)
  print(_paint(title.ljust(LINE_WIDTH), "title", colour))
  print("=" * LINE_WIDTH)
  print("\n".join(hot_boxes(draws, game, colour)))
  print("\n  " + _paint("TRENDS BY POSITION", "section", colour))
  print("\n".join(trend_report(draws, cues)))
  if review:
    print("\n  " + _paint("RECOMMENDATIONS VS RESULTS", "section", colour))
    print("\n".join("  " + line for line in review))
  print("\n  " + _paint(f"TICKETS FOR DRAW #{target}", "section", colour))
  for c in combos:
    print(
        f"  #{c['ticket']:02d}: "
        + _paint(ticket_line(bonus_type, c), "ticket", colour)
    )
  print("\n  " + _paint("AT THE COUNTER", "section", colour))
  print("\n".join("  " + line for line in shopping_rules(game)))
  if notes:
    print()
  for note in notes:
    print("  " + _paint(note, "note", colour))


def trend_report(draws: List[Dict], cues: Dict) -> List[str]:
  """Plain-language summary of the four cues for one lottery."""
  if not draws:
    return []
  pad = (lambda v: str(v)) if cues["digit_mode"] else (lambda v: f"{v:02d}")

  def hot_text(values: List[int]) -> str:
    top = sorted(Counter(values).items(), key=lambda t: (-t[1], t[0]))[:3]
    top = [(v, c) for v, c in top if c > 1]
    return " ".join(f"{pad(v)}(x{c})" for v, c in top) or "none repeated"

  lines = []
  for pos in range(cues["pick_count"]):
    vals = [d["nums"][pos] for d in draws]
    lo_v, hi_v = (v + cues["lo"] for v in cues["band"][pos])
    usual = (
        "" if cues["digit_mode"] else f"usual {pad(lo_v)}-{pad(hi_v)} | "
    )
    a, b = _hot_zone(draws, pos, cues)
    lines.append(
        f"  No.{pos + 1}: {usual}hovering"
        f" {pad(a)}-{pad(b)} | hot {hot_text(vals)} | last {pad(vals[-1])}"
    )
  slots = ", ".join(
      f"No.{i + 1}-{i + 2}: {c}" for i, c in enumerate(cues["seq_count"])
  )
  lines.append(
      f"  Back-to-back pairs in {cues['pair_rate']:.0%} of draws ({slots})"
  )
  return lines


def build_tickets(
    draws: List[Dict],
    game: str,
    strengths: Dict[str, float],
    tickets: Optional[int] = None,
    super_max: int = 40,
    letter_method: str = "last 3 weeks",
    super_method: str = "all cues",
) -> Tuple[List[Dict], Dict]:
  """Suggested tickets for the next draw (ticket_count(game) by default)."""
  _, _, pick_count, max_ball, bonus_type = GAMES[game]
  digit_mode = game in DIGIT_GAMES
  tickets = tickets or ticket_count(game)
  cues = measure_cues(draws, pick_count, max_ball, digit_mode)
  bonuses = pick_bonuses(
      draws, bonus_type, tickets, super_max, letter_method, super_method
  )
  picks = pick_tickets(cues, strengths, tickets, cover_positions(game))
  combos = []
  for i, nums in enumerate(picks):
    combos.append({
        "ticket": i + 1,
        "bonus": bonuses[i],
        "nums": nums,
        "formatted": " ".join(
            str(n) if digit_mode else f"{n:02d}" for n in nums
        ),
        "sum": int(sum(nums)),
    })
  return combos, cues


def ticket_line(bonus_type: str, combo: Dict) -> str:
  """Format one ticket the way it is printed on the DLB ticket.

  Kapruka: letter, the 4 main numbers, then the special number last
  (bonus "A-35" with numbers 07 22 50 72 -> "A    07 22 50 72 35").
  Other games: bonus (letter or zodiac) first, then the numbers.
  The bonus itself stays stored as "A-35" for logging and grading.
  """
  bonus = combo["bonus"]
  nums = combo["formatted"]
  if bonus_type == "kapruka":
    m_b = re.fullmatch(r"([A-Z])-(\d{1,2})", str(bonus))
    if m_b:
      return f"{m_b.group(1):<4} {nums} {int(m_b.group(2)):02d}"
    return f"{bonus:<4} {nums}" if bonus else nums
  if bonus_type == "zodiac":
    return f"{bonus:<11}  {nums}"
  return f"{bonus:<4} {nums}" if bonus else nums


def run_all_8(
    tickets: Optional[int] = None,
    pages: int = 12,
    days: int = 45,
    strengths: Optional[Dict[str, float]] = None,
    kapruka_super_max: int = 40,
    reset_cache: bool = True,
    data_dir: str = "dlb_data",
    debug: bool = False,
) -> pd.DataFrame:
  """Fixed cue strengths (all 1.0 unless given), no learning."""
  _MAIN_PAGE_CACHE.clear()  # always use a fresh copy of the main results page
  strengths = {**{c: 1.0 for c in CUES}, **(strengths or {})}
  all_records = []
  for gkey, (gname, *_) in GAMES.items():
    draws, _ = load_l45_window(
        data_dir=data_dir,
        game_key=gkey,
        days=days,
        pages=pages,
        kapruka_super_max=kapruka_super_max,
        reset_cache=reset_cache,
        debug=debug,
    )
    if not draws:
      print(f"\n=== {gname}: no draws fetched ===")
      continue
    combos, cues = build_tickets(
        draws, gkey, strengths, tickets, kapruka_super_max
    )
    print_game(gkey, draws, cues, combos, notes=[])
    for c in combos:
      all_records.append({
          "game_key": gkey,
          "lottery": gname,
          "l45d_draws": len(draws),
          "ticket": c["ticket"],
          "bonus": c["bonus"],
          "numbers": c["formatted"],
          "sum": c["sum"],
      })
  return pd.DataFrame(all_records)


# =====================================================================
# PART 3 - daily learner
# =====================================================================


DATA_DIR = "dlb_data"
STATE_PATH = os.path.join(DATA_DIR, "learning_state_v2.json")
PRED_PATH = os.path.join(DATA_DIR, "predictions_v2.csv")
SCORE_PATH = os.path.join(DATA_DIR, "prediction_scores_v2.csv")
LEARN_LOG_PATH = os.path.join(DATA_DIR, "learning_log_v2.csv")

WINDOW_DAYS = 45  # each expert sees the 45 days before the draw it predicts
FETCH_DAYS = 120  # how far back each run refreshes the history
FETCH_PAGES = 14
MIN_WINDOW_DRAWS = 20  # skip learning on draws with too little history
REPLAY_DRAWS = 30  # first run: past draws whose recommendations are replayed
FEEDBACK_PRIOR = 20.0  # right numbers needed before feedback counts fully
DECAY = 0.97  # forgetting factor per learned draw (~33-draw memory)



def _strengths(hot: float, seq: float, order: float, zone: float) -> Dict:
  return {"hot": hot, "seq": seq, "order": order, "zone": zone}


# Candidate cue mixes. The learner weighs them by how well each one predicted
# past draws; the tickets use the weighted average strengths.
EXPERTS: Dict[str, Dict[str, float]] = {
    "all cues, light": _strengths(0.5, 0.5, 0.5, 0.5),
    "all cues": _strengths(1, 1, 1, 1),
    "all cues, strong": _strengths(1.5, 1.5, 1.5, 1.5),
    "hot numbers": _strengths(1, 0, 0, 0),
    "sequences": _strengths(0, 1, 0, 0),
    "order": _strengths(0, 0, 1, 0),
    "hovering range": _strengths(0, 0, 0, 1),
    "all but hot": _strengths(0, 1, 1, 1),
    "all but sequences": _strengths(1, 0, 1, 1),
    "all but order": _strengths(1, 1, 0, 1),
    "all but range": _strengths(1, 1, 1, 0),
}


# ----------------------------------------------------------------- history


def _history_path(game: str) -> str:
  return os.path.join(DATA_DIR, f"{game}_history.csv")


def update_history(game: str, debug: bool = False) -> List[Dict]:
  """Merge freshly fetched draws into the game's growing history file."""
  _, _, pick_count, max_ball, _ = GAMES[game]
  digit_mode = game in DIGIT_GAMES
  by_draw: Dict[int, Dict] = {}

  path = _history_path(game)
  if os.path.exists(path):
    df = pd.read_csv(path)
    for _, r in df.iterrows():
      nums = [int(x) for x in str(r["nums"]).split(",") if x.strip()]
      nums = _validate_nums(nums, pick_count, max_ball, digit_mode)
      if nums is None:
        continue
      by_draw[int(r["draw_no"])] = {
          "draw_no": int(r["draw_no"]),
          "date": str(r["date"]),
          "bonus": "" if pd.isna(r["bonus"]) else str(r["bonus"]),
          "nums": nums,
          "sum": int(sum(nums)),
      }

  for row in fetch_l45_draws_for_game(
      game, days=FETCH_DAYS, pages=FETCH_PAGES, debug=debug
  ):
    by_draw[row["draw_no"]] = {
        k: row[k] for k in ("draw_no", "date", "bonus", "nums", "sum")
    }

  hist = sorted(by_draw.values(), key=lambda r: (r["date"], r["draw_no"]))
  os.makedirs(DATA_DIR, exist_ok=True)
  pd.DataFrame([
      {
          "draw_no": r["draw_no"],
          "date": r["date"],
          "bonus": r["bonus"],
          "nums": ",".join(str(n) for n in r["nums"]),
      }
      for r in hist
  ]).pipe(_atomic_write_csv, path)
  return hist


def window_before(hist: List[Dict], date_str: str, inclusive: bool) -> List[Dict]:
  """Draws in the WINDOW_DAYS days before date_str (optionally including it)."""
  end = datetime.strptime(date_str, "%Y-%m-%d")
  start = (end - timedelta(days=WINDOW_DAYS)).strftime("%Y-%m-%d")
  if inclusive:
    start = (end - timedelta(days=WINDOW_DAYS - 1)).strftime("%Y-%m-%d")
    return [r for r in hist if start <= r["date"] <= date_str]
  return [r for r in hist if start <= r["date"] < date_str]


# ----------------------------------------------------------------- scoring


def window_cues(window: List[Dict], game: str) -> Dict:
  _, _, pick_count, max_ball, _ = GAMES[game]
  return measure_cues(window, pick_count, max_ball, game in DIGIT_GAMES)


def learned_strengths(log_w: Dict[str, float]) -> Dict[str, float]:
  """Average cue strengths, weighted by how well each mix has predicted.

  Never below MIN_STRENGTH, so all four cues always shape the tickets.
  tuned_strengths then adjusts this using the results of past tickets.
  """
  lw = np.array([log_w[k] for k in EXPERTS])
  w = np.exp(lw - lw.max())
  w /= w.sum()
  return {
      c: max(
          MIN_STRENGTH,
          float(sum(wi * e[c] for wi, e in zip(w, EXPERTS.values()))),
      )
      for c in CUES
  }


def update_weights(log_w: Dict[str, float], cues: Dict, nums: List[int]) -> None:
  for k, e in EXPERTS.items():
    log_w[k] = DECAY * log_w[k] + skill_score(cues, e, nums)


def _new_learner(game: str) -> Dict:
  """Empty learning state for one lottery."""
  return {
      # What counts as right when learning from tickets.
      "right_by": "sequence" if game in SEQUENCE_PRIZES else "number",
      "log_w": {k: 0.0 for k in EXPERTS},
      "last_learned_draw": 0,
      "learned_draws": [],
      "n_learned": 0,
      "mix_score_sum": 0.0,
      "mix_numbers": 0,
      # Feedback from comparing recommendations with results:
      "credit": {c: 0.0 for c in CUES},
      "evidence": 0.0,
      "letter_score": {m: 0.0 for m in LETTER_METHODS},
      "super_score": {m: 0.0 for m in SUPER_METHODS},
      "checks": [],
  }


def feedback_factors(g: Dict) -> Dict[str, float]:
  """How far past recommendations push each cue: x0.5 to x2, 1 = no change."""
  scale = 2.0 * np.sqrt(g["evidence"] + FEEDBACK_PRIOR)
  return {
      c: float(2.0 ** np.clip(g["credit"][c] / scale, -1.0, 1.0)) for c in CUES
  }


def tuned_strengths(g: Dict) -> Dict[str, float]:
  """Cue strengths for the next tickets: learned from draws, then fine-tuned
  by how the recommendations compared with the actual results."""
  factor = feedback_factors(g)
  return {c: v * factor[c] for c, v in learned_strengths(g["log_w"]).items()}


def best_method(scores: Dict[str, float]) -> str:
  return max(scores, key=scores.get)  # ties: the first one, the default


def right_numbers(game: str, ticket: List[int], drawn: List[int]) -> List[bool]:
  """Which numbers of a ticket were right."""
  if game in DIGIT_GAMES:
    return [a == b for a, b in zip(ticket, drawn)]
  return [n in drawn for n in ticket]


def _runs(ticket: List[int], drawn: List[int]) -> Tuple[int, int]:
  """Length of the right run from the first digit and from the last digit."""
  same = [a == b for a, b in zip(ticket, drawn)]
  first = same.index(False) if False in same else len(same)
  last = same[::-1].index(False) if False in same else len(same)
  return first, last


def _paid_runs(
    game: str, ticket: List[int], drawn: List[int]
) -> Dict[str, int]:
  """Longest run from each end that wins a prize (0 = none)."""
  table = SEQUENCE_PRIZES[game]
  k = len(ticket)
  first, last = _runs(ticket, drawn)
  if first == k:
    return {"first": k, "last": k}
  return {
      "first": first if first in table["first"] else 0,
      "last": last if last in table["last"] else 0,
  }


def winning_numbers(
    game: str, ticket: List[int], drawn: List[int]
) -> List[bool]:
  """Which numbers count towards a win (sequence games: only paid runs)."""
  if game not in SEQUENCE_PRIZES:
    return right_numbers(game, ticket, drawn)
  runs, k = _paid_runs(game, ticket, drawn), len(ticket)
  return [i < runs["first"] or i >= k - runs["last"] for i in range(k)]


def prizes_won(
    game: str,
    ticket: List[int],
    drawn: List[int],
    letter_right: bool,
    super_right: bool = False,
) -> List[Tuple[str, int]]:
  """Every way a ticket won by the official table, as (name, Rs.), top first.

  A better prize replaces the smaller ones inside it: First 3 is not also
  listed as First 2, and 1 Number + Letter is not also listed as Letter.
  """
  k = len(ticket)
  if game in SEQUENCE_PRIZES:
    wins = _sequence_prizes(game, ticket, drawn, letter_right)
  else:
    table = NUMBER_PRIZES[game]
    n = sum(right_numbers(game, ticket, drawn))
    sign = "Zodiac Sign" if GAMES[game][4] == "zodiac" else "Letter"
    name = "1 Number" if n == 1 else f"{n} Numbers"
    if n == k and super_right and letter_right:
      return [(f"JACKPOT: {name} + {sign} + Super", table["all_letter_super"])]
    wins = []
    if letter_right and n in table["bonus"]:
      label = f"{name} + {sign}" if n else sign
      if n == k and "super" not in table:
        label = f"JACKPOT: {label}"
      wins.append((label, table["bonus"][n]))
    elif n:
      wins.append((name, table["numbers"][n]))
    if super_right:
      wins = [w for w in wins if n < k]
      wins.append(
          (f"{name} + Super", table["all_super"])
          if n == k
          else ("Super Number", table["super"])
      )
  return sorted(wins, key=lambda w: -w[1])


def _sequence_prizes(
    game: str, ticket: List[int], drawn: List[int], letter_right: bool
) -> List[Tuple[str, int]]:
  table, k = SEQUENCE_PRIZES[game], len(ticket)
  runs = _paid_runs(game, ticket, drawn)
  if runs["first"] == k:
    if letter_right:
      return [(f"JACKPOT: All {k} Numbers + Letter", table["all_letter"])]
    return [(f"All {k} Numbers", table["all"])]
  wins = []
  for side, run in runs.items():
    if run:
      name = f"{run} Numbers" if run > 1 else "Number"
      wins.append((f"{side.title()} {name}", table[side][run]))
  if "any_order" in table and sorted(ticket) == sorted(drawn):
    wins.append((f"All {k} Numbers in any order", table["any_order"]))
  if letter_right:
    wins.append(("Letter", table["letter"]))
  return wins


def _random_win_chance(game: str) -> float:
  """Chance that a random ticket wins any prize in this game.

  Leaves out Dhana Sampatha's "any order" prize, which adds under 0.1%.
  """
  _, _, pick_count, max_ball, bonus_type = GAMES[game]
  if game in SEQUENCE_PRIZES:
    lose = 1.0
    for side in ("first", "last"):
      if SEQUENCE_PRIZES[game][side]:
        lose *= 1.0 - 0.1 ** min(SEQUENCE_PRIZES[game][side])
  else:
    lose = comb(max_ball - pick_count, pick_count) / comb(max_ball, pick_count)
  if bonus_type != "none":
    lose *= 1.0 - 1.0 / len(ZODIACS if bonus_type == "zodiac" else LETTERS)
  if bonus_type == "kapruka":
    lose *= 1.0 - 1.0 / 40
  return 1.0 - lose


def learn_from_tickets(
    g: Dict, game: str, cues: Dict, tickets: List[List[int]], drawn: List[int]
) -> None:
  """Credit the cues that the right numbers came from.

  For each cue, the right numbers on the tickets are compared with all numbers
  on the tickets. If the right ones scored higher than usual on a cue, that
  cue gains strength; if lower, it loses strength. Older results fade.
  In sequence games only digits in a winning run count as right.
  """
  t = np.array(tickets, dtype=int) - cues["lo"]
  right = np.array([winning_numbers(game, x, drawn) for x in tickets])
  pos = np.arange(cues["pick_count"])
  values = {c: cues[c][pos, t] for c in ("hot", "order", "zone")}
  in_pair = np.zeros(t.shape)
  for slot in pos[:-1]:
    bonus = cues["seq"][slot] * (t[:, slot + 1] - t[:, slot] == 1)
    in_pair[:, slot] += bonus
    in_pair[:, slot + 1] += bonus
  values["seq"] = in_pair
  for c in CUES:
    v = values[c]
    spread = float(v.std())
    gain = (
        float(((v[right] - v.mean()) / spread).sum()) if spread > 1e-9 else 0.0
    )
    g["credit"][c] = DECAY * g["credit"][c] + gain
  g["evidence"] = DECAY**2 * g["evidence"] + float(right.sum())


def learn_from_bonus(
    g: Dict, game: str, window: List[Dict], actual: str, tickets: int = 10
) -> None:
  """Score each bonus method: would its top picks have included the result?"""
  bonus_type = GAMES[game][4]
  if bonus_type == "none" or not actual:
    return
  letter, sup = _split_kapruka(str(actual).upper())
  n_labels = len(ZODIACS if bonus_type == "zodiac" else LETTERS)
  for m in LETTER_METHODS:
    hit = letter in rank_letters(window, bonus_type, m)[:tickets]
    g["letter_score"][m] = (
        DECAY * g["letter_score"][m] + hit - tickets / n_labels
    )
  if sup is not None:
    for m in SUPER_METHODS:
      hit = sup in rank_supers(window, 40, m)[:tickets]
      g["super_score"][m] = DECAY * g["super_score"][m] + hit - tickets / 40


# ----------------------------------------------------------------- state


def load_state() -> Dict:
  state: Dict = {}
  if os.path.exists(STATE_PATH):
    try:
      with open(STATE_PATH) as f:
        state = json.load(f)
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
      # A damaged file must not stop every future run. Keep it for
      # inspection and start learning again.
      backup = f"{STATE_PATH}.corrupt-{datetime.now():%Y%m%d-%H%M%S}"
      os.replace(STATE_PATH, backup)
      print(
          f"  [warn] {STATE_PATH} was damaged ({exc}); moved it to {backup}"
          " and started learning again."
      )
      state = {}
  for game in GAMES:
    new = _new_learner(game)
    g = state.get(game, {})
    same_parts = all(
        set(g.get(part, {})) == set(new[part])
        for part in ("log_w", "credit", "letter_score", "super_score")
    )
    same_parts &= g.get("right_by", "number") == new["right_by"]
    # A state from an older version is relearned from the saved history.
    state[game] = g if same_parts else new
  return state


def save_state(state: Dict) -> None:
  _atomic_write_text(STATE_PATH, json.dumps(state, indent=1))


def _saved_tickets() -> Dict[Tuple[str, int], List[Dict]]:
  """Tickets recommended on earlier runs, by game and target draw."""
  saved: Dict[Tuple[str, int], List[Dict]] = {}
  if os.path.exists(PRED_PATH):
    df = pd.read_csv(PRED_PATH, dtype={"bonus": str, "nums": str})
    for _, r in df.iterrows():
      saved.setdefault((r["game"], int(r["target_draw"])), []).append({
          "ticket": int(r["ticket"]),
          "bonus": "" if pd.isna(r["bonus"]) else r["bonus"],
          "nums": [int(x) for x in r["nums"].split()],
      })
  return saved


def learn(
    game: str,
    hist: List[Dict],
    state: Dict,
    saved: Dict[Tuple[str, int], List[Dict]],
) -> int:
  """Learn from every draw not learned yet, oldest first.

  Each draw teaches twice: how well the cues predicted it, and how the
  tickets recommended for it compared with the actual result. If no tickets
  were saved for a draw (first run, or a skipped day), the ones that would
  have been recommended are replayed from the results known before it.
  """
  g = state[game]
  # A set, not a high-water mark: a draw that arrives late (after a newer one
  # was learned, for example after a network error) is still learned.
  learned_set = set(g["learned_draws"])
  replay_from = {r["draw_no"] for r in hist[-REPLAY_DRAWS:]}
  log_rows = []
  learned = 0
  for draw in hist:
    if draw["draw_no"] in learned_set:
      continue
    window = window_before(hist, draw["date"], inclusive=False)
    if len(window) < MIN_WINDOW_DRAWS:
      continue
    cues = window_cues(window, game)
    strengths = tuned_strengths(g)
    # Scored BEFORE learning from it, so this is a fair test.
    mix_s = skill_score(cues, strengths, draw["nums"])

    tickets = saved.get((game, draw["draw_no"]))
    was_saved = tickets is not None
    if not was_saved and draw["draw_no"] in replay_from:
      tickets, _ = build_tickets(
          window,
          game,
          strengths,
          letter_method=best_method(g["letter_score"]),
          super_method=best_method(g["super_score"]),
      )
    if tickets:
      learn_from_tickets(
          g, game, cues, [t["nums"] for t in tickets], draw["nums"]
      )
      g["checks"].append(_check(game, draw, tickets, was_saved))
      g["checks"] = sorted(g["checks"], key=lambda c: c["draw_no"])
      g["checks"] = g["checks"][-REPLAY_DRAWS:]
    learn_from_bonus(g, game, window, draw["bonus"])
    update_weights(g["log_w"], cues, draw["nums"])

    learned_set.add(draw["draw_no"])
    g["last_learned_draw"] = max(g["last_learned_draw"], draw["draw_no"])
    g["n_learned"] += 1
    g["mix_score_sum"] += mix_s
    g["mix_numbers"] += len(draw["nums"])
    best = max(g["log_w"], key=g["log_w"].get)
    log_rows.append({
        "game": game,
        "draw_no": draw["draw_no"],
        "date": draw["date"],
        "mix_skill_per_number": round(mix_s / len(draw["nums"]), 4),
        "best_expert": best,
    })
    learned += 1
  g["learned_draws"] = sorted(learned_set)
  if log_rows:
    df = pd.DataFrame(log_rows)
    df.to_csv(
        LEARN_LOG_PATH,
        mode="a",
        header=not os.path.exists(LEARN_LOG_PATH),
        index=False,
    )
  return learned


def _check(game: str, draw: Dict, tickets: List[Dict], was_saved: bool) -> Dict:
  """Compare one set of recommended tickets with the actual result."""
  letter, sup = _split_kapruka(draw["bonus"])
  rows = []
  for t in tickets:
    flags = winning_numbers(game, t["nums"], draw["nums"])
    t_letter, t_sup = _split_kapruka(t["bonus"])
    rows.append({
        "ticket": t["ticket"],
        "nums": t["nums"],
        "right": flags,
        "letter": t_letter if t_letter and t_letter == letter else "",
        "super": t_sup if t_sup is not None and t_sup == sup else None,
    })
  return {
      "draw_no": draw["draw_no"],
      "date": draw["date"],
      "drawn": draw["nums"],
      "bonus": draw["bonus"],
      "saved": was_saved,
      "rows": rows,
  }


def _prize_lines(game: str, checks: List[Dict]) -> List[str]:
  """Winning tickets of the last draw, by the official prize table."""
  pad = (lambda v: str(v)) if game in DIGIT_GAMES else (lambda v: f"{v:02d}")

  def wins_of(check: Dict) -> List[List[Tuple[str, int]]]:
    return [
        prizes_won(
            game,
            r["nums"],
            check["drawn"],
            bool(r["letter"]),
            r["super"] is not None,
        )
        for r in check["rows"]
    ]

  last = checks[-1]
  winners = [(r, w) for r, w in zip(last["rows"], wins_of(last)) if w]
  winners.sort(key=lambda rw: -rw[1][0][1])
  lines = []
  for r, wins in winners:
    marked = " ".join(
        f"[{pad(n)}]" if ok else f" {pad(n)} "
        for n, ok in zip(r["nums"], r["right"])
    )
    won = ", ".join(f"{name} Rs. {rs:,}" for name, rs in wins)
    lines.append(f"  #{r['ticket']:02d} {marked}  {won}")
  if not winners:
    lines.append("  no winning ticket")
  lines.append(
      f"Winning tickets: {len(winners)} of {len(last['rows'])} | top prize on"
      f" each: Rs. {sum(w[0][1] for _, w in winners):,} in total"
  )
  every = [bool(w) for c in checks for w in wins_of(c)]
  lines.append(
      f"Last {len(checks)} draws: {np.mean(every):.0%} of tickets won"
      f" | random: {_random_win_chance(game):.0%}"
  )
  return lines


def review_lines(game: str, g: Dict) -> List[str]:
  """Plain-language comparison of recommendations with actual results."""
  if not g["checks"]:
    return []
  last = g["checks"][-1]
  digit_mode = game in DIGIT_GAMES
  pad = (lambda v: str(v)) if digit_mode else (lambda v: f"{v:02d}")
  result = " ".join(pad(n) for n in last["drawn"])
  lines = [
      f"Draw #{last['draw_no']} ({last['date']}) result:"
      f" {str(last['bonus']) + '  ' if last['bonus'] else ''}{result}"
  ]
  if not last["saved"]:
    lines.append("(no saved tickets for this draw: replayed instead)")
  lines.extend(_prize_lines(game, g["checks"]))
  n_saved = sum(c["saved"] for c in g["checks"])
  lines.append(
      f"  ({n_saved} with saved tickets, {len(g['checks']) - n_saved} replayed)"
  )
  names = {"hot": "hot", "seq": "pairs", "order": "order", "zone": "range"}
  lines.append(
      "Fine-tuned: "
      + ", ".join(
          f"{names[c]} {f - 1:+.0%}" for c, f in feedback_factors(g).items()
      )
  )
  bonus_type = GAMES[game][4]
  if bonus_type != "none":
    kind = "Star signs" if bonus_type == "zodiac" else "Letters"
    text = f"{kind} ranked by: {best_method(g['letter_score'])}"
    if bonus_type == "kapruka":
      text += f" | supers by: {best_method(g['super_score'])}"
    lines.append(text)
  return lines


# ------------------------------------------------------- prediction ledger


def _ticket_matches(game: str, ticket: List[int], drawn: List[int]) -> int:
  return sum(right_numbers(game, ticket, drawn))


def _random_expected(game: str) -> float:
  _, _, pick_count, max_ball, _ = GAMES[game]
  if game in DIGIT_GAMES:
    return pick_count / 10.0
  return pick_count * pick_count / float(max_ball)


def _add_prizes(scores: pd.DataFrame) -> pd.DataFrame:
  """Fill in the winning ways and top prize for every graded ticket.

  Works from the saved tickets and results, so tickets graded by an older
  version get their prizes too.
  """
  won, prize = [], []
  for _, r in scores.iterrows():
    wins = prizes_won(
        r["game"],
        [int(x) for x in str(r["ticket_nums"]).split()],
        [int(x) for x in str(r["drawn_nums"]).split()],
        str(r["bonus_hit"]) == "True",
        str(r["super_hit"]) == "True",
    )
    won.append(" + ".join(name for name, _ in wins))
    prize.append(wins[0][1] if wins else 0)
  return scores.assign(won=won, prize_rs=prize)


def grade_predictions(hists: Dict[str, List[Dict]]) -> None:
  if not os.path.exists(PRED_PATH):
    return
  preds = pd.read_csv(PRED_PATH, dtype={"bonus": str, "nums": str})
  done = set()
  if os.path.exists(SCORE_PATH):
    old = pd.read_csv(SCORE_PATH)
    done = set(zip(old["game"], old["target_draw"], old["ticket"]))
  rows = []
  for _, p in preds.iterrows():
    key = (p["game"], int(p["target_draw"]), int(p["ticket"]))
    if key in done:
      continue
    drawn = next(
        (r for r in hists.get(p["game"], []) if r["draw_no"] == key[1]), None
    )
    if drawn is None:
      continue  # draw not out yet
    ticket = [int(x) for x in str(p["nums"]).split()]
    has_bonus = isinstance(p["bonus"], str) and p["bonus"] not in ("", "nan")
    letter, sup = _split_kapruka(p["bonus"] if has_bonus else "")
    drawn_letter, drawn_sup = _split_kapruka(drawn["bonus"])
    rows.append({
        "game": p["game"],
        "target_draw": key[1],
        "draw_date": drawn["date"],
        "ticket": key[2],
        "ticket_nums": p["nums"],
        "drawn_nums": " ".join(str(n) for n in drawn["nums"]),
        "matches": _ticket_matches(p["game"], ticket, drawn["nums"]),
        "random_expected": round(_random_expected(p["game"]), 3),
        "bonus_hit": has_bonus and letter == drawn_letter,
        "super_hit": sup is not None and sup == drawn_sup,
    })
  scores = pd.DataFrame(rows)
  if os.path.exists(SCORE_PATH):
    old = pd.read_csv(SCORE_PATH)
    if not rows and "prize_rs" in old and old["prize_rs"].notna().all():
      return
    scores = pd.concat([old, scores], ignore_index=True) if rows else old
  if not scores.empty:
    _atomic_write_csv(_add_prizes(scores), SCORE_PATH)


def log_predictions(game: str, target_draw: int, combos: List[Dict]) -> None:
  new = pd.DataFrame([
      {
          "issued": datetime.now().strftime("%Y-%m-%d"),
          "game": game,
          "target_draw": target_draw,
          "ticket": c["ticket"],
          "bonus": c["bonus"],
          "nums": " ".join(str(n) for n in c["nums"]),
      }
      for c in combos
  ])
  if os.path.exists(PRED_PATH):
    old = pd.read_csv(PRED_PATH, dtype={"bonus": str, "nums": str})
    # A rerun for the same upcoming draw replaces that draw's tickets.
    old = old[~((old["game"] == game) & (old["target_draw"] == target_draw))]
    new = pd.concat([old, new], ignore_index=True)
  _atomic_write_csv(new, PRED_PATH)


def ledger_summary(game: str) -> str:
  if not os.path.exists(SCORE_PATH):
    return "graded tickets: none yet"
  df = pd.read_csv(SCORE_PATH)
  df = df[df["game"] == game]
  if df.empty:
    return "graded tickets: none yet"
  return (
      f"your saved tickets: {len(df)} | won {(df['prize_rs'] > 0).mean():.0%}"
      f" vs random {_random_win_chance(game):.0%} | prizes Rs."
      f" {int(df['prize_rs'].sum()):,}"
  )


# ----------------------------------------------------------------- main


def run_daily(tickets: Optional[int] = None, debug: bool = False) -> pd.DataFrame:
  _MAIN_PAGE_CACHE.clear()  # always use a fresh copy of the main results page
  os.makedirs(DATA_DIR, exist_ok=True)
  state = load_state()
  saved = _saved_tickets()  # earlier recommendations, to compare with results
  if not all(state[g]["checks"] for g in GAMES):
    print("First run of this version: comparing past recommendations with"
          " results. This takes a little longer than usual...")

  hists = {game: update_history(game, debug=debug) for game in GAMES}
  grade_predictions(hists)

  out_rows = []
  for game, (gname, *_) in GAMES.items():
    hist = hists[game]
    newly = learn(game, hist, state, saved)
    g = state[game]

    if not hist:
      print(f"\n=== {gname}: no draws fetched ===")
      continue
    latest = hist[-1]
    window = window_before(hist, latest["date"], inclusive=True)
    strengths = tuned_strengths(g)
    combos, cues = build_tickets(
        window,
        game,
        strengths,
        tickets,
        letter_method=best_method(g["letter_score"]),
        super_method=best_method(g["super_score"]),
    )
    target = latest["draw_no"] + 1
    log_predictions(game, target, combos)

    skill = (
        g["mix_score_sum"] / g["mix_numbers"] if g["mix_numbers"] else 0.0
    )
    print_game(game, window, cues, combos, notes=[
        f"learned from {g['n_learned']} draws (+{newly} new) | skill vs"
        f" random: {skill:+.4f} per number (0 = random)",
        "cue strength: "
        + ", ".join(f"{c} {v:.2f}" for c, v in strengths.items()),
        ledger_summary(game),
    ], review=review_lines(game, g))
    for c in combos:
      out_rows.append({
          "game": game,
          "lottery": gname,
          "target_draw": target,
          "ticket": c["ticket"],
          "bonus": c["bonus"],
          "numbers": c["formatted"],
      })

  save_state(state)
  return pd.DataFrame(out_rows)


# ------------------------------------------------------------- backtest


def _backtest_game(args: Tuple[str, List[Dict], int, Optional[int]]) -> Dict:
  """Replay past draws: predict each one using only earlier results."""
  game, hist, n_test, tickets = args
  g = _new_learner(game)
  skills, hits, wins, draw_won, best = [], [], [], [], 0
  cue_skill = {k: 0.0 for k in EXPERTS}
  usable = [
      (d, w)
      for d in hist
      for w in [window_before(hist, d["date"], inclusive=False)]
      if len(w) >= MIN_WINDOW_DRAWS
  ]
  first_test = max(0, len(usable) - n_test)
  for i, (draw, window) in enumerate(usable):
    cues = window_cues(window, game)
    if i >= first_test:
      strengths = tuned_strengths(g)
      skills.append(skill_score(cues, strengths, draw["nums"]))
      for k, e in EXPERTS.items():
        cue_skill[k] += skill_score(cues, e, draw["nums"])
      combos, _ = build_tickets(
          window,
          game,
          strengths,
          tickets,
          letter_method=best_method(g["letter_score"]),
          super_method=best_method(g["super_score"]),
      )
      picks = [c["nums"] for c in combos]
      rows = _check(game, draw, combos, was_saved=False)["rows"]
      won = [
          bool(prizes_won(game, r["nums"], draw["nums"], bool(r["letter"]),
                          r["super"] is not None))
          for r in rows
      ]
      wins.extend(won)
      draw_won.append(any(won))
      m = [_ticket_matches(game, t, draw["nums"]) for t in picks]
      learn_from_tickets(g, game, cues, picks, draw["nums"])
      hits.append(float(np.mean(m)))
      best = max(best, max(m))
    learn_from_bonus(g, game, window, draw["bonus"])
    update_weights(g["log_w"], cues, draw["nums"])
  n = len(hits)
  chance = _random_expected(game)
  se = float(np.std(hits, ddof=1) / np.sqrt(n)) if n > 1 else 0.0
  return {
      "lottery": GAMES[game][0],
      "draws": n,
      "avg_matches": round(float(np.mean(hits)), 3) if n else None,
      "random": round(chance, 3),
      "z": round((float(np.mean(hits)) - chance) / se, 2) if se else None,
      "best_ticket": best,
      "skill_per_draw": round(float(np.mean(skills)), 4) if n else None,
      "best_mix": max(cue_skill, key=cue_skill.get),
      "won": f"{np.mean(wins):.1%}" if wins else "-",
      "won_random": f"{_random_win_chance(game):.1%}",
      "any_ticket_won": f"{np.mean(draw_won):.1%}" if draw_won else "-",
  }


def run_backtest(
    n_test: int = 150, tickets: Optional[int] = None
) -> pd.DataFrame:
  """Test the method on the last n_test draws of each game.

  z is the difference from random in standard errors: between -2 and +2 means
  no real difference. Does not touch the learner's files.
  """
  _MAIN_PAGE_CACHE.clear()
  days = n_test + 2 * WINDOW_DAYS + 30
  jobs = [
      (g, fetch_l45_draws_for_game(g, days=days, pages=days // 5), n_test,
       tickets)
      for g in GAMES
  ]
  with ProcessPoolExecutor(max_workers=min(4, os.cpu_count() or 1)) as pool:
    df = pd.DataFrame(pool.map(_backtest_game, jobs))
  print(df.to_string(index=False))
  return df


# =====================================================================
# Entry point
# =====================================================================

if __name__ == "__main__":
  if "--backtest" in sys.argv:
    run_backtest()
  elif "--fixed" in sys.argv:
    run_all_8(data_dir=DATA_DIR)
  else:
    # Daily learner (recommended). Run once a day after the draws are out.
    run_daily()
