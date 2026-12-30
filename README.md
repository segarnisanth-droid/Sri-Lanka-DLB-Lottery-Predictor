# Sri Lanka DLB Lottery Predictor

An open-source **DLB lottery number predictor** for Sri Lanka, written in Python. It studies the last 45 days of draws using four trend cues, learns from every new result, and suggests 10 sets of numbers per game for the next draw (12 for Lagna Wasana, one per star sign).

> **Please note:** This tool does not guarantee wins. Lottery draws are random, and past trends have not been shown to improve the odds. This is an unofficial project, not affiliated with the Development Lotteries Board (DLB).

## Supported DLB lotteries

- Shanida Wasana
- Lagna Wasana
- Sasiri
- Ada Kotipathi
- Supiri Dhana Sampatha
- Super Ball
- Jaya Sampatha
- Kapruka

## How the lottery predictor works

It uses a rolling 45-day window and looks at each position (1st number, 2nd number and so on) separately. Four cues are measured:

| Cue | What it looks at |
|---|---|
| **Hot numbers** | Numbers that came up repeatedly at the same position, including Kapruka's super number |
| **Back-to-back pairs** | How often neighbours such as 24, 25 appear, and in which positions |
| **Order** | The usual low-to-high range of each position |
| **Hovering range** | The narrow range a position has been in lately, and how often numbers repeat from one draw to the next |

Then it:

1. **Scores every possible combination** and keeps the strongest ones that share no numbers. Nothing is picked at random, so the same results always give the same suggestions.
2. **Makes every suggestion unique.** No two suggestions for a game share a main number, letter, zodiac sign or super number. Digit games have only ten digits, so there two suggestions may match in one position at most. Numbers from the latest draw are left out, except for the first and last digits in Supiri Dhana Sampatha.
3. **Follows the pair trend.** The share of suggestions with a back-to-back pair matches the share of recent draws that had one.
4. **Learns from its own results.** Each run compares its earlier suggestions with the actual results, finds which cues the right numbers came from, and fine-tunes the next suggestions for that lottery. The comparison is printed on every run. Every lottery is checked against its official DLB prize table, with the prize shown for each winning ticket.
5. **Covers the small prizes.** The 10 Supiri Dhana Sampatha suggestions use every first digit and every last digit once, and the 12 Lagna Wasana suggestions use every star sign once. One of them always wins a prize, but it may be only Rs. 40, far less than the set costs.
6. **Prints rules for the counter.** Paper tickets are pre-printed, so the exact suggestions are often not on sale. Each game shows a simple rule for choosing from the tickets that are.

Supiri Dhana Sampatha and Jaya Sampatha are digit games, so the low-to-high order limit does not apply to them.

The [product requirements document](PRD%20%281%29.md) has the full details.

## Installation

You need Python 3 installed.

```bash
git clone https://github.com/segarnisanth-droid/Sri-Lanka-DLB-Lottery-Predictor.git
cd Sri-Lanka-DLB-Lottery-Predictor
pip install numpy pandas requests
```

## Usage

```bash
python3 Lottery.py               # adaptive predictor (recommended)
python3 Lottery.py --fixed       # all cues at equal strength, no learning
python3 Lottery.py --backtest    # test the method on past draws
```

On Windows, use `python` instead of `python3` if needed. Each run shows the hot numbers, letters, star signs and super numbers for every lottery, followed by its suggestions. Run it once a day after the draws are published, and keep the `dlb_data/` folder, because it stores what the predictor has learned.

## Frequently asked questions

### Can this predict winning DLB lottery numbers?

No tool can reliably predict a random draw. This one suggests numbers based on recent trends and shows how its suggestions compare with random picks. In a test on the last 150 draws of each game (December 2026), its suggestions matched about as many numbers as random ones.

### What does the skill score mean?

A score of 0 means the predictor did no better than random. Above 0 is better and below 0 is worse. A long-run score slightly below 0 is expected, because the cues stay switched on even when they do not predict.

### Is this an official DLB app?

No. It is an independent project. Always check results through DLB's official channels.

## Responsible play

Suggestions are for information and entertainment. Play only if you are of legal age, and never spend more than you can afford to lose.

## License

Released under the [MIT License](LICENSE).
