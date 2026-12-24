"""DLB lottery results tracker, ticket generator and daily learner (one file).

Usage:
    python3 dlb_lottery.py            # daily learner (recommended, run daily)
    python3 dlb_lottery.py --fixed    # fixed trend settings, no learning

PART 1 - scraper + model (was dlb_l45.py)
  Fetches the last 45 days of results for 8 DLB lotteries from www.dlb.lk
  (history pages + the latest draw on the main results page), parses numbers
  and bonuses (letter / zodiac / Kapruka letter-super), and builds a
  recency-weighted "hot number" model with an AR(1) sum target.

PART 2 - daily learner (was dlb_learn.py)
  Each run:
  1. Fetches the last FETCH_DAYS of draws and merges them into a growing
     history file per game (dlb_data/<game>_history.csv).
  2. Grades yesterday's logged tickets against the real draw
     (dlb_data/prediction_scores.csv).
  3. Learns from every draw it has not seen yet. 37 "experts" (36 settings of
     half-life x hot-power x prior strength, plus a pure-random baseline)
     each predict that draw from the 45 days before it, and are scored by the
     log-probability they gave the numbers that actually came out, relative
     to pure random (0 = random, > 0 = better than random). Expert weights
     are updated by Bayesian averaging with a forgetting factor.
     State is saved in dlb_data/learning_state.json.
  4. Generates tickets from the weighted mix of experts on the current L45
     window, logs them (dlb_data/predictions.csv) and prints them.

Keep the dlb_data folder between runs: it is the learner's memory.

Honest note: DLB draws are random. The learner measures its own skill against
random guessing. Expect it to hover around 0; it adapts which settings it
uses, but it cannot make draws predictable.
"""

import json
import os
import re
import sys
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Tuple
from urllib.parse import urljoin

import numpy as np
import pandas as pd
import requests
from scipy.stats import chisquare


# =====================================================================
# PART 1 - scraper, parser, trend model, ticket generator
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


def _ar1_sum(
    draw_sums: List[float], default_sum: float, lo: float, hi: float,
    ts_blend: float,
) -> float:
  if len(draw_sums) >= 2:
    y = np.array(draw_sums, dtype=float)
    y_prev, y_curr = y[:-1], y[1:]
    denom = float(np.sum((y_prev - np.mean(y_prev)) ** 2))
    if denom > 1e-9:
      phi = float(
          np.sum((y_prev - np.mean(y_prev)) * (y_curr - np.mean(y_curr)))
          / denom
      )
      phi = float(np.clip(phi, -0.85, 0.95))
    else:
      phi = 0.25
    mu = float(np.mean(y))
    ar1_next = mu + phi * (y[-1] - mu)
    ewm_val = float(
        pd.Series(y).ewm(span=min(7, len(y)), adjust=False).mean().iloc[-1]
    )
    return float(
        np.clip((1.0 - ts_blend) * ar1_next + ts_blend * ewm_val, lo, hi)
    )
  if len(draw_sums) == 1:
    return float(draw_sums[0])
  return default_sum


def _recency_weights(
    l45_draws: List[Dict], half_life_days: Optional[float]
) -> np.ndarray:
  """Weight each draw by age inside the L45 window (newest draw = 1.0).

  weight = 0.5 ** (age_days / half_life_days), rescaled so the weights
  average 1.0. The total evidence then still equals the number of draws,
  so alpha_prior keeps the same meaning. half_life_days=None -> flat.
  """
  n = len(l45_draws)
  if n == 0:
    return np.zeros(0)
  if not half_life_days:
    return np.ones(n)
  dates = [datetime.strptime(d["date"], "%Y-%m-%d") for d in l45_draws]
  latest = max(dates)
  ages = np.array([(latest - dt).days for dt in dates], dtype=float)
  w = np.power(0.5, ages / float(half_life_days))
  return w * n / w.sum()


def _window_seed(l45_draws: List[Dict], game_idx: int) -> int:
  """Seed tied to the L45 window: same data -> same tickets; new draw -> new."""
  if not l45_draws:
    return 100 + game_idx * 17
  last = max(l45_draws, key=lambda r: (r["date"], r["draw_no"]))
  return int(last["date"].replace("-", "")) * 1000 + last["draw_no"] % 1000 + (
      game_idx * 17
  )


def fit_l45_model(
    l45_draws: List[Dict],
    pick_count: int,
    max_ball: int,
    alpha_prior: float = 1.25,
    ts_blend: float = 0.35,
    hot_power: float = 2.0,
    digit_mode: bool = False,
    half_life_days: Optional[float] = 15.0,
) -> Dict:
  weights = _recency_weights(l45_draws, half_life_days)
  if digit_mode:
    return _fit_digit_model(
        l45_draws, pick_count, alpha_prior, ts_blend, hot_power, weights
    )

  balls = np.arange(1, max_ball + 1)
  n_balls = len(balls)

  num_counts = {int(k): 0 for k in range(1, max_ball + 1)}
  trend_counts = np.zeros(n_balls, dtype=float)
  draw_sums: List[float] = []

  for d, w in zip(l45_draws, weights):
    draw_sums.append(float(d["sum"]))
    for n in d["nums"]:
      if 1 <= n <= max_ball:
        num_counts[int(n)] += 1
        trend_counts[int(n) - 1] += w

  # Raw counts for the chi-square test (it needs real counts);
  # recency-weighted counts for the trend model.
  obs_freq = np.array([num_counts[int(b)] for b in balls], dtype=float)
  total_picks = float(obs_freq.sum())

  if total_picks > 0:
    expected = np.full(n_balls, total_picks / n_balls, dtype=float)
    chi2_stat, p_val = chisquare(f_obs=obs_freq, f_exp=expected)
  else:
    chi2_stat, p_val = 0.0, 1.0

  ar1_sum = _ar1_sum(
      draw_sums,
      default_sum=float(pick_count * (max_ball + 1) / 2.0),
      lo=pick_count * 1.0,
      hi=pick_count * float(max_ball),
      ts_blend=ts_blend,
  )

  concentration = alpha_prior * n_balls
  posterior_mean = (trend_counts + alpha_prior) / (
      float(trend_counts.sum()) + concentration
  )
  hot_scores = np.power(posterior_mean * n_balls, hot_power)
  ball_probs = hot_scores / np.sum(hot_scores)

  top_idx = np.argsort(-trend_counts, kind="stable")[:6]
  top_balls = [int(balls[i]) for i in top_idx]

  return {
      "balls": balls,
      "obs_freq": obs_freq,
      "ball_probs": ball_probs,
      "chi2": float(chi2_stat),
      "p_val": float(p_val),
      "ar1_sum": float(ar1_sum),
      "top_balls": top_balls,
      "n_draws": len(l45_draws),
      "digit_mode": False,
  }


def _fit_digit_model(
    l45_draws: List[Dict],
    pick_count: int,
    alpha_prior: float,
    ts_blend: float,
    hot_power: float,
    weights: np.ndarray,
) -> Dict:
  """Positional model for digit games: one 0-9 distribution per position."""
  digits = np.arange(0, 10)
  pos_counts = np.zeros((pick_count, 10), dtype=float)
  trend_pos = np.zeros((pick_count, 10), dtype=float)
  draw_sums: List[float] = []
  for d, w in zip(l45_draws, weights):
    draw_sums.append(float(d["sum"]))
    for pos, n in enumerate(d["nums"][:pick_count]):
      if 0 <= n <= 9:
        pos_counts[pos, int(n)] += 1
        trend_pos[pos, int(n)] += w

  pooled = pos_counts.sum(axis=0)
  total = float(pooled.sum())
  if total > 0:
    chi2_stat, p_val = chisquare(
        f_obs=pooled, f_exp=np.full(10, total / 10.0)
    )
  else:
    chi2_stat, p_val = 0.0, 1.0

  ar1_sum = _ar1_sum(
      draw_sums,
      default_sum=pick_count * 4.5,
      lo=0.0,
      hi=pick_count * 9.0,
      ts_blend=ts_blend,
  )

  posterior = (trend_pos + alpha_prior) / (
      trend_pos.sum(axis=1, keepdims=True) + alpha_prior * 10
  )
  hot = np.power(posterior * 10, hot_power)
  pos_probs = hot / hot.sum(axis=1, keepdims=True)

  top_digits = [
      int(digits[i])
      for i in np.argsort(-trend_pos.sum(axis=0), kind="stable")[:6]
  ]

  return {
      "balls": digits,
      "obs_freq": pooled,
      "ball_probs": pos_probs,  # shape (pick_count, 10)
      "chi2": float(chi2_stat),
      "p_val": float(p_val),
      "ar1_sum": float(ar1_sum),
      "top_balls": top_digits,
      "n_draws": len(l45_draws),
      "digit_mode": True,
  }


def _sample_bonus(
    l45_draws: List[Dict],
    bonus_type: str,
    rng: np.random.Generator,
    kapruka_super_max: int = 40,
    half_life_days: Optional[float] = 15.0,
) -> str:
  if bonus_type == "none":
    return ""
  weights = _recency_weights(l45_draws, half_life_days)
  if bonus_type == "zodiac":
    counts = np.ones(len(ZODIACS), dtype=float)
    for d, w in zip(l45_draws, weights):
      b = str(d.get("bonus", "")).upper()
      if b in ZODIACS:
        counts[ZODIACS.index(b)] += 2.0 * w
    return str(rng.choice(ZODIACS, p=counts / counts.sum()))

  if bonus_type == "letter":
    counts = np.ones(len(LETTERS), dtype=float)
    for d, w in zip(l45_draws, weights):
      b = str(d.get("bonus", "")).upper()
      if b in LETTERS:
        counts[LETTERS.index(b)] += 2.0 * w
    return str(rng.choice(LETTERS, p=counts / counts.sum()))

  if bonus_type == "kapruka":
    sup_max = max(1, min(int(kapruka_super_max), 40))
    l_counts = np.ones(len(LETTERS), dtype=float)
    s_counts = np.ones(sup_max, dtype=float)
    for d, w in zip(l45_draws, weights):
      b = str(d.get("bonus", "")).upper()
      m = re.match(r"^([A-Z])[-–](\d{1,2})$", b)
      if m:
        ch = m.group(1)
        val = int(m.group(2))
        if ch in LETTERS:
          l_counts[LETTERS.index(ch)] += 2.0 * w
        if 1 <= val <= sup_max:
          s_counts[val - 1] += 2.0 * w
    let_pick = str(rng.choice(LETTERS, p=l_counts / l_counts.sum()))
    sup_pick = int(
        rng.choice(np.arange(1, sup_max + 1), p=s_counts / s_counts.sum())
    )
    return f"{let_pick}-{sup_pick:02d}"

  return ""


def generate_l45_combinations(
    l45_draws: List[Dict],
    pick_count: int,
    max_ball: int,
    bonus_type: str,
    tickets: int = 10,
    alpha_prior: float = 1.25,
    ts_blend: float = 0.35,
    hot_power: float = 2.0,
    kapruka_super_max: int = 40,
    seed: int = 42,
    digit_mode: bool = False,
    half_life_days: Optional[float] = 15.0,
    probs_override: Optional[np.ndarray] = None,
) -> Tuple[List[Dict], Dict]:
  model = fit_l45_model(
      l45_draws=l45_draws,
      pick_count=pick_count,
      max_ball=max_ball,
      alpha_prior=alpha_prior,
      ts_blend=ts_blend,
      hot_power=hot_power,
      digit_mode=digit_mode,
      half_life_days=half_life_days,
  )
  if probs_override is not None:
    # Probabilities supplied by an outside learner (see dlb_learn.py).
    model["ball_probs"] = np.asarray(probs_override, dtype=float)
  rng = np.random.default_rng(seed)
  balls = model["balls"]
  probs = model["ball_probs"]
  target_sum = model["ar1_sum"]

  def _draw_candidate() -> List[int]:
    if digit_mode:
      # Positional digits, repeats allowed, order kept.
      return [int(rng.choice(balls, p=probs[pos])) for pos in range(pick_count)]
    return sorted(
        int(x)
        for x in rng.choice(balls, size=pick_count, replace=False, p=probs)
    )

  seen_full_combos = set()
  seen_num_sets = set()
  combos: List[Dict] = []
  attempts = 0
  max_attempts = tickets * 500

  while len(combos) < tickets and attempts < max_attempts:
    attempts += 1
    best_candidate = None
    best_diff = float("inf")
    for _ in range(12):
      picked = _draw_candidate()
      diff = abs(sum(picked) - target_sum)
      if diff < best_diff:
        best_diff = diff
        best_candidate = picked

    if best_candidate is None:
      continue

    num_key = tuple(best_candidate)
    if num_key in seen_num_sets:
      continue

    bonus = _sample_bonus(
        l45_draws=l45_draws,
        bonus_type=bonus_type,
        rng=rng,
        kapruka_super_max=kapruka_super_max,
        half_life_days=half_life_days,
    )
    full_key = (bonus, num_key)
    if full_key in seen_full_combos:
      continue

    seen_full_combos.add(full_key)
    seen_num_sets.add(num_key)
    fmt = (
        " ".join(str(n) for n in best_candidate)
        if digit_mode
        else " ".join(f"{n:02d}" for n in best_candidate)
    )
    combos.append({
        "ticket": len(combos) + 1,
        "bonus": bonus,
        "nums": best_candidate,
        "formatted": fmt,
        "sum": int(sum(best_candidate)),
    })

  return combos, model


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
    tickets: int = 10,
    pages: int = 12,
    days: int = 45,
    alpha_prior: float = 1.25,
    ts_blend: float = 0.35,
    hot_power: float = 2.0,
    kapruka_super_max: int = 40,
    reset_cache: bool = True,
    data_dir: str = "dlb_data",
    debug: bool = False,
    half_life_days: Optional[float] = 15.0,
) -> pd.DataFrame:
  _MAIN_PAGE_CACHE.clear()  # always use a fresh copy of the main results page
  all_records = []

  for idx, (
      gkey,
      (gname, _, pick_count, max_ball, bonus_type),
  ) in enumerate(GAMES.items(), start=1):
    digit_mode = gkey in DIGIT_GAMES
    l45_draws, _ = load_l45_window(
        data_dir=data_dir,
        game_key=gkey,
        days=days,
        pages=pages,
        kapruka_super_max=kapruka_super_max,
        reset_cache=reset_cache,
        debug=debug,
    )

    combos, model = generate_l45_combinations(
        l45_draws=l45_draws,
        pick_count=pick_count,
        max_ball=max_ball,
        bonus_type=bonus_type,
        tickets=tickets,
        alpha_prior=alpha_prior,
        ts_blend=ts_blend,
        hot_power=hot_power,
        kapruka_super_max=kapruka_super_max,
        seed=_window_seed(l45_draws, idx),
        digit_mode=digit_mode,
        half_life_days=half_life_days,
    )

    top_str = " ".join(
        str(n) if digit_mode else f"{n:02d}" for n in model["top_balls"]
    )
    print(
        f"\n=== {gname} ({len(combos)} combos | L{days}d: {model['n_draws']}"
        f" draws | Chi2={model['chi2']:.1f} p={model['p_val']:.3f} |"
        f" AR1_sum={model['ar1_sum']:.1f} | Top(trend):{top_str}) ==="
    )
    for c in combos:
      print(f"  #{c['ticket']:02d}: {ticket_line(bonus_type, c)}")

    for c in combos:
      all_records.append({
          "game_key": gkey,
          "lottery": gname,
          "l45d_draws": model["n_draws"],
          "chi2": round(model["chi2"], 2),
          "p_val": round(model["p_val"], 4),
          "ar1_sum": round(model["ar1_sum"], 2),
          "ticket": c["ticket"],
          "bonus": c["bonus"],
          "numbers": c["formatted"],
          "sum": c["sum"],
      })

  return pd.DataFrame(all_records)


# =====================================================================
# PART 2 - daily learner
# =====================================================================


DATA_DIR = "dlb_data"
STATE_PATH = os.path.join(DATA_DIR, "learning_state.json")
PRED_PATH = os.path.join(DATA_DIR, "predictions.csv")
SCORE_PATH = os.path.join(DATA_DIR, "prediction_scores.csv")
LEARN_LOG_PATH = os.path.join(DATA_DIR, "learning_log.csv")

WINDOW_DAYS = 45  # each expert sees the 45 days before the draw it predicts
FETCH_DAYS = 120  # how far back each run refreshes the history
FETCH_PAGES = 14
MIN_WINDOW_DRAWS = 20  # skip learning on draws with too little history
DECAY = 0.97  # forgetting factor per learned draw (~33-draw memory)

HALF_LIVES: List[Optional[float]] = [None, 7.0, 15.0, 30.0]
HOT_POWERS = [1.0, 2.0, 3.0]
ALPHAS = [0.5, 1.25, 3.0]
EXPERTS: List[Dict] = [
    {"half_life_days": h, "hot_power": p, "alpha_prior": a}
    for h in HALF_LIVES
    for p in HOT_POWERS
    for a in ALPHAS
]
# Pure random baseline (hot_power=0 makes every number equally likely).
# If no trend setting beats chance, the learner can shift its weight here.
EXPERTS.append({"half_life_days": None, "hot_power": 0.0, "alpha_prior": 1.25})


def expert_key(e: Dict) -> str:
  if e["hot_power"] == 0:
    return "random baseline"
  hl = "flat" if e["half_life_days"] is None else f"{e['half_life_days']:g}d"
  return f"hl={hl} hp={e['hot_power']:g} a={e['alpha_prior']:g}"


EXPERT_KEYS = [expert_key(e) for e in EXPERTS]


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


def expert_probs(window: List[Dict], game: str, e: Dict) -> np.ndarray:
  _, _, pick_count, max_ball, _ = GAMES[game]
  model = fit_l45_model(
      window,
      pick_count,
      max_ball,
      alpha_prior=e["alpha_prior"],
      hot_power=e["hot_power"],
      digit_mode=game in DIGIT_GAMES,
      half_life_days=e["half_life_days"],
  )
  return np.asarray(model["ball_probs"], dtype=float)


def log_score(probs: np.ndarray, nums: List[int], game: str) -> float:
  """Log-probability given to the drawn numbers, relative to random.

  Summed over the numbers in the draw; 0 means exactly as good as random.
  """
  if game in DIGIT_GAMES:
    return float(
        sum(np.log(probs[pos][d] * 10.0) for pos, d in enumerate(nums))
    )
  n_balls = len(probs)
  return float(sum(np.log(probs[n - 1] * n_balls) for n in nums))


def mixture(log_w: Dict[str, float], probs_by_key: Dict[str, np.ndarray]):
  keys = list(probs_by_key)
  lw = np.array([log_w[k] for k in keys])
  w = np.exp(lw - lw.max())
  w /= w.sum()
  mix = sum(wi * probs_by_key[k] for wi, k in zip(w, keys))
  return mix, dict(zip(keys, w))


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
    g = state.setdefault(game, {})
    g.setdefault("log_w", {})
    for k in EXPERT_KEYS:
      g["log_w"].setdefault(k, 0.0)
    g.setdefault("last_learned_draw", 0)
    g.setdefault("n_learned", 0)
    g.setdefault("mix_score_sum", 0.0)
    g.setdefault("mix_numbers", 0)
  return state


def save_state(state: Dict) -> None:
  _atomic_write_text(STATE_PATH, json.dumps(state, indent=1))


def learn(game: str, hist: List[Dict], state: Dict) -> int:
  """Update expert weights from every draw not learned yet."""
  g = state[game]
  if "learned_draws" not in g:
    # State saved by an older version kept only the highest learned draw.
    # Treat every draw up to it that is in the history as learned.
    g["learned_draws"] = sorted(
        r["draw_no"] for r in hist if r["draw_no"] <= g["last_learned_draw"]
    )
  # A set, not a high-water mark: a draw that arrives late (after a newer one
  # was learned, for example after a network error) is still learned.
  learned_set = set(g["learned_draws"])
  log_rows = []
  learned = 0
  for draw in hist:
    if draw["draw_no"] in learned_set:
      continue
    window = window_before(hist, draw["date"], inclusive=False)
    if len(window) < MIN_WINDOW_DRAWS:
      continue
    probs_by_key = {
        k: expert_probs(window, game, e) for k, e in zip(EXPERT_KEYS, EXPERTS)
    }
    mix, _ = mixture(g["log_w"], probs_by_key)
    mix_s = log_score(mix, draw["nums"], game)  # scored BEFORE learning
    for k, probs in probs_by_key.items():
      g["log_w"][k] = DECAY * g["log_w"][k] + log_score(
          probs, draw["nums"], game
      )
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


# ------------------------------------------------------- prediction ledger


def _ticket_matches(game: str, ticket: List[int], drawn: List[int]) -> int:
  if game in DIGIT_GAMES:  # positional digit matches
    return sum(1 for a, b in zip(ticket, drawn) if a == b)
  return len(set(ticket) & set(drawn))


def _random_expected(game: str) -> float:
  _, _, pick_count, max_ball, _ = GAMES[game]
  if game in DIGIT_GAMES:
    return pick_count / 10.0
  return pick_count * pick_count / float(max_ball)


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
    bonus_hit = (
        str(p["bonus"]).split("-")[0] == str(drawn["bonus"]).split("-")[0]
        if isinstance(p["bonus"], str) and p["bonus"] not in ("", "nan")
        else False
    )
    rows.append({
        "game": p["game"],
        "target_draw": key[1],
        "draw_date": drawn["date"],
        "ticket": key[2],
        "ticket_nums": p["nums"],
        "drawn_nums": " ".join(str(n) for n in drawn["nums"]),
        "matches": _ticket_matches(p["game"], ticket, drawn["nums"]),
        "random_expected": round(_random_expected(p["game"]), 3),
        "bonus_hit": bonus_hit,
    })
  if rows:
    pd.DataFrame(rows).to_csv(
        SCORE_PATH,
        mode="a",
        header=not os.path.exists(SCORE_PATH),
        index=False,
    )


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
      f"graded tickets: {len(df)} | avg matches {df['matches'].mean():.2f}"
      f" vs random {df['random_expected'].iloc[0]:.2f}"
  )


# ----------------------------------------------------------------- main


def run_daily(tickets: int = 10, debug: bool = False) -> pd.DataFrame:
  _MAIN_PAGE_CACHE.clear()  # always use a fresh copy of the main results page
  os.makedirs(DATA_DIR, exist_ok=True)
  state = load_state()

  hists = {game: update_history(game, debug=debug) for game in GAMES}
  grade_predictions(hists)

  out_rows = []
  for idx, (game, (gname, _, pick_count, max_ball, bonus_type)) in enumerate(
      GAMES.items(), start=1
  ):
    digit_mode = game in DIGIT_GAMES
    hist = hists[game]
    newly = learn(game, hist, state)
    g = state[game]

    if not hist:
      print(f"\n=== {gname}: no draws fetched ===")
      continue
    latest = hist[-1]
    window = window_before(hist, latest["date"], inclusive=True)
    probs_by_key = {
        k: expert_probs(window, game, e) for k, e in zip(EXPERT_KEYS, EXPERTS)
    }
    mix, weights = mixture(g["log_w"], probs_by_key)
    best_key = max(weights, key=weights.get)
    best = EXPERTS[EXPERT_KEYS.index(best_key)]

    combos, model = generate_l45_combinations(
        l45_draws=window,
        pick_count=pick_count,
        max_ball=max_ball,
        bonus_type=bonus_type,
        tickets=tickets,
        alpha_prior=best["alpha_prior"],
        hot_power=best["hot_power"],
        half_life_days=best["half_life_days"],
        seed=_window_seed(window, idx),
        digit_mode=digit_mode,
        probs_override=mix,
    )
    target = latest["draw_no"] + 1
    log_predictions(game, target, combos)

    skill = (
        g["mix_score_sum"] / g["mix_numbers"] if g["mix_numbers"] else 0.0
    )
    print(
        f"\n=== {gname} | for draw #{target} | L{WINDOW_DAYS}d:"
        f" {len(window)} draws ==="
    )
    print(
        f"  learned from {g['n_learned']} draws (+{newly} new) | skill vs"
        f" random: {skill:+.4f} per number (0 = random)"
    )
    print(
        f"  top setting: {best_key} (weight {weights[best_key]:.0%}) |"
        f" {ledger_summary(game)}"
    )
    for c in combos:
      print(f"  #{c['ticket']:02d}: {ticket_line(bonus_type, c)}")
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


# =====================================================================
# Entry point
# =====================================================================

if __name__ == "__main__":
  if "--fixed" in sys.argv:
    # Fixed trend settings, no learning (the original dlb_l45.py behaviour).
    run_all_8(
        tickets=10,
        pages=12,
        days=45,
        alpha_prior=1.25,
        ts_blend=0.35,
        hot_power=2.0,
        kapruka_super_max=40,
        reset_cache=True,
        data_dir=DATA_DIR,
        debug=False,
        half_life_days=15.0,  # recent-trend weight inside L45; None = flat
    )
  else:
    # Daily learner (recommended). Run once a day after the draws are out.
    run_daily(tickets=10)
