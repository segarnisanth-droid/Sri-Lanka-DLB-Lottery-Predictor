# PRD: DLB Lottery Number Predictor

> **Please note:** This tool suggests numbers based on trends in past draws. It does not guarantee wins. Lottery draws are random, so past trends have not been shown to improve the odds. Independent project, not affiliated with the Development Lotteries Board (DLB) of Sri Lanka.

## 1. Overview

A Python-based number predictor for DLB lotteries. It measures four trend cues at each number position over the last 45 days, scores every possible combination, and suggests the 10 strongest sets of numbers per game for the next draw.

The predictor adapts. After each new draw it checks which cues scored best for that lottery and gives them more influence over the next prediction.

## 2. Problem

People who play the lottery often choose numbers by habit, birthdays or guesswork. Those who want to use past draws have to study them by hand, and usually rely on one simple method, such as counting the most frequent numbers.

## 3. Product goal

Give users a quick, data-driven way to choose their numbers, using several trend cues instead of one, and show openly how those predictions perform.

### Goals

- Find number trends in recent draws, position by position, for each lottery.
- Show the hot numbers, letters, star signs and super numbers for each lottery on every run.
- Combine the four cues into a single score for every possible combination.
- Give the same suggestions for the same results, with nothing picked at random.
- Learn from every new draw and adjust automatically.
- Compare performance with random picks, so users can judge the results themselves.

### Non-goals

- Guaranteeing wins or claiming better odds.
- Serving as a results website or results archive. Past draws are only an input to the predictor.
- Selling tickets or checking prizes.

## 4. Target users

- Lottery players who want a data-driven way to choose numbers.
- Data and Python enthusiasts interested in trend modelling.

## 5. How the predictor finds a trend

This is the core of the product. DLB lists the main numbers from low to high, so the 1st number, 2nd number and so on each behave differently. The predictor studies every position separately.

### 5.1 The four cues

Each cue compares what happened in the last 45 days with what an even draw would produce at that position.

| Cue | What it looks at | Example |
|---|---|---|
| **Hot numbers** | Numbers that came up repeatedly at the same position. Newer draws count more (half weight after 20 days). | 04 came first four times |
| **Back-to-back pairs** | How often a number is followed by the next one up, and in which positions. | 24, 25 |
| **Order** | The broad low-to-high range each position lands in. | 1st number usually 04-25 |
| **Hovering range** | The narrow range a position has been in lately (half weight after 10 days), and how often numbers repeat from one draw to the next. | Around 30-36 |

A trend with little evidence is pulled back towards "no trend", so one or two lucky results do not dominate.

### 5.2 Learning how much each cue counts

- 11 mixes of the four cues, such as "all cues" or "hot numbers only", each predict every draw using only the draws before it.
- Each mix is scored on how much probability it gave to the numbers that came out. Older scores gradually fade.
- The better a mix scores, the more it shapes the cue strengths for that lottery.
- Every cue keeps a minimum strength of 0.5 before the fine-tuning below. Learning can raise or lower a cue but never switch it off.

**Fine-tuning from its own recommendations.** On every run, each new result is compared with the 10 suggestions made for that draw:

1. The numbers that were right are compared with all the numbers suggested.
2. If the right numbers scored higher than usual on a cue, that cue gains strength. If they scored lower, it loses strength.
3. The change is limited to between half and double, starts small, and older results gradually fade, so one lucky draw cannot take over.
4. Letters, star signs and super numbers are fine-tuned too: several ways of ranking them are compared with the actual results, and the best one so far is used.

If a day was skipped, or on the first run, the suggestions that would have been made are replayed using only the results known at the time (up to the last 30 draws). Running again without a new result changes nothing.

### 5.3 Choosing the suggestions

Every possible combination is scored, and the strongest are chosen under these rules:

| Rule | Detail |
|---|---|
| **Stay in the usual range** | Each number falls in the middle 70% of recent results for its position. If those numbers run out, the range is widened. Not used for digit games. |
| **Every suggestion is unique** | No two suggestions for a game share a main number. Digit games have only ten digits, so there two suggestions may match in one position at most. |
| **No repeats from the last draw** | Numbers from the latest draw are left out. In digit games, the same digit is not used in the same position. |
| **No double digits** | In digit games, the same digit never appears twice in a row. |
| **Pairs follow the trend** | The share of suggestions with a back-to-back pair matches the share of recent draws that had one, in the positions where pairs have been landing. If there was any pair in the window, at least one suggestion has one. |

If a game has too few numbers to meet every rule, the limits are relaxed as little as possible.

**Bonus:** each suggestion gets a different letter or zodiac sign, hottest first. Kapruka super numbers use the hot, order and hovering cues, also with a different one on each suggestion.

```
Last 45 days -> four cues per position -> score every combination -> 10 suggestions
                        ^                                                  |
                        +------------ learn from the next draw <-----------+
```

### 5.4 Digit games

Supiri Dhana Sampatha and Jaya Sampatha are digit games: digits 0-9 in a fixed order, not listed low to high. In all 533 draws checked (July 2025 to December 2026), Jaya Sampatha was the last four digits and the same letter as that day's Supiri Dhana Sampatha.

**Supiri Dhana Sampatha winnings.** This lottery pays for sequences, so its suggestions are checked against the official prize table, not by counting right digits:

| Winning sequence | First digits (Rs.) | Last digits (Rs.) |
|---|---|---|
| 1 number | 40 | 40 |
| 2 numbers | 120 | 200 |
| 3 numbers | 200 | 2,000 |
| 4 numbers | 2,000 | 20,000 |
| 5 numbers | 100,000 | 100,000 |

| Other ways to win | Prize (Rs.) |
|---|---|
| English letter | 40 |
| All 6 numbers in any order | 500 |
| All 6 numbers | 2,500,000 |
| All 6 numbers + letter | Jackpot, from 20,000,000 |

- Digits must be right in an unbroken run from the first digit or from the last digit. A right digit in the middle wins nothing.
- Every way a ticket won is shown. Totals count only the top prize on each ticket.
- Fine-tuning for this lottery credits only digits in a winning run.
- About 22% of random tickets win something, nearly always Rs. 40. In the 150-draw backtest, 22.7% of suggestions won.

Source: [DLB lottery page](https://www.dlb.lk/lottery/en), December 2026.

### 5.5 Hot lists

Every run prints a hot list for each lottery, counted over the same 45 days:

| List | Lotteries |
|---|---|
| **Hot numbers** (any position) | Shanida Wasana, Lagna Wasana, Sasiri, Ada Kotipathi, Super Ball, Kapruka |
| **Hot digits** (any position) | Supiri Dhana Sampatha, Jaya Sampatha |
| **Hot letters** | All except Lagna Wasana and Sasiri |
| **Hot star signs** | Lagna Wasana |
| **Hot super numbers** | Kapruka |

- Each list shows up to 12 items, most hits first. Equal hits are ordered by the most recent.
- Only items that came up more often than normal are listed, so some lists are shorter than 12. "Normal" is the average number of hits each item would get by chance, and is printed at the top of the box.
- The hot lists are for information and do not change the suggestions, which use the position-by-position cues in 5.1.

- Each list has its own box above the tickets. Boxes are coloured in terminals that support it and use plain characters, so they stay readable elsewhere.

```
  +- HOT LETTERS (normal: 1.7 times each) -----------------------+
  |  R x4   F x4   Z x3   G x3   C x3   K x3                     |
  |  S x2   D x2   B x2   L x2   V x2   Q x2                     |
  +--------------------------------------------------------------+
```

## 6. User experience

1. The user runs the predictor once a day.
2. It learns from any new draws.
3. For each lottery it prints, in this order:
   - the hot lists, each in its own box;
   - the trends by position (usual range, hovering range, hot numbers and pairs);
   - its last suggestions against the actual result, and how each cue was fine-tuned;
   - 10 suggestions for the next draw;
   - what it has learned, the strength of each cue, and performance against random picks.

```bash
pip install numpy pandas requests

python3 Lottery.py               # adaptive predictor (recommended)
python3 Lottery.py --fixed       # all cues at equal strength, no learning
python3 Lottery.py --backtest    # test the method on past draws
```

Keep the `dlb_data/` folder between runs, because it holds what the predictor has learned.

**Games covered:** Shanida Wasana, Lagna Wasana, Sasiri, Ada Kotipathi, Supiri Dhana Sampatha, Super Ball, Jaya Sampatha and Kapruka.

## 7. Key requirements

| Requirement | Why it matters |
|---|---|
| Use all four cues, by position | Avoids depending on a single view of the data |
| Same results give the same suggestions | Makes the output explainable and repeatable |
| Score each draw before learning from it | Keeps the performance figures fair |
| Adjust cue strengths after every new draw | Keeps predictions current |
| Fine-tune from its own suggestions against actual results | Lets each lottery's results shape its next suggestions |
| Save and grade every adaptive suggestion | Gives users a real track record |
| Show the hot lists on every run, with the normal count | Lets users see what is trending and how unusual it is |
| Show results against random picks | Lets users judge the predictor honestly |

## 8. Success measures

- 10 suggestions are produced for every game on each daily run.
- Every saved suggestion is graded once its draw result is available.
- **Average matches** are reported against the number expected from random picks.
- **Skill score** is reported on every run: 0 equals random, and above 0 is better than random. Because draws are random, and the cues stay switched on even when they do not predict, a long-run score slightly below 0 is expected.

### Backtest results

Average numbers matched per suggestion over the last 150 draws of each game (December 2026), using only earlier results for each prediction:

| Lottery | Predictor | Random |
|---|---|---|
| Shanida Wasana | 0.195 | 0.200 |
| Lagna Wasana | 0.250 | 0.258 |
| Sasiri | 0.199 | 0.180 |
| Ada Kotipathi | 0.211 | 0.211 |
| Supiri Dhana Sampatha | 0.637 | 0.600 |
| Super Ball | 0.183 | 0.200 |
| Jaya Sampatha | 0.425 | 0.400 |
| Kapruka | 0.223 | 0.213 |

Overall this is about the same as random. Some games came out slightly above and some below, as luck would produce.

## 9. Risks and limitations

- **Randomness:** a trend in past draws may be chance and may not continue. Some items will always be above normal by luck, so a hot number is not more likely to come up next.
- **Fine-tuning:** it adapts to past results, but in testing it did not make the suggestions better than random.
- **Short-term luck:** a good run over a few draws does not prove the predictor works.
- **Data source:** predictions depend on dlb.lk being available and keeping its current layout.
- **Rule changes:** number ranges and the Supiri Dhana Sampatha prizes are set in the code and may need updating.

## 10. Possible future work

- Test more window lengths, such as 30, 90 and 180 days
- Study wider gaps between numbers, not only back-to-back pairs
- Charts showing trends and performance over time
- A simple web or mobile interface

## 11. Responsible play

Suggestions are for information and entertainment. Play only if you are of legal age, and never spend more than you can afford to lose.
