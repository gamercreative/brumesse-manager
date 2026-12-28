# The design

> **One light in a grey room. Light means: look here.**

![The four signs on their cards: off, calm, working and needs you. By night above, by day below](images/signs.png)

Brumesse takes care of your agents so that you don't have to watch them. When you do look, there is one question: does
anything need me? The window answers it before you have read a word. What needs you has the full light, and everything
else keeps quiet.

The idea is older than any screen. Around 1600 Caravaggio and those who learned from him put a scene into the dark and
let light fall only on what counts ([tenebrism](https://en.wikipedia.org/wiki/Tenebrism)). In 1933 Hedwig von Restorff
showed that in a row of things that are alike, people remember
[the one that is different](https://en.wikipedia.org/wiki/Von_Restorff_effect). With five different ones nothing is
different any more, and that is why the first rule is so strict.

## Ten rules

1. **One light.** A page has one lit button at most, and a graph one lit line.
2. **The more light, the more it needs you.** Off is an empty ring, calm a quiet dot, working a light on its way round,
   and a full light needs you. There is always a word beside it.
3. **Only she glows.** On the icon a small light shines over her open hand. A button is bright, but it doesn't shine.
4. **Black, white and grey.** The tones below and nothing in between.
5. **Flat inside, a thin line at the edge.** No shadow, no gradient, no glass.
6. **Two typefaces.** Italiana gives a page its name. Hanken Grotesk says everything else, and only commands, files and
   logs are in the computer's own typewriter face.
7. **Night first.** Day is the same, turned round: what was light is dark.
8. **Things fade.** Nothing slides in, bounces or blinks. Whoever asked the system for less motion gets none.
9. **Light is quick, weight is slow.** What you touch answers within 0.2 seconds. A switch takes 0.4, and the small
   light 6 for its way round.
10. **A calm voice.** Short, whole sentences: what happened, what was done, what you can do.

## The signs

The scripts name a state, and `ui/style.css` turns it into a brightness.

| It is | You see | Class | For example |
|---|---|---|---|
| off | an empty ring | `dot` | a server that is stopped, a chat that failed: it is over |
| calm | a quiet dot | `dot on` | a server that answers |
| working | a small light on its way round | `dot busy`, `spinner` | an agent that writes, a model that loads |
| in need of you | the full light | `dot bad` | an agent that waits for your answer, an alert |

The menu bar says the same with her shape. An outline means that nothing waits for you. A full shape means that
something does, and the number beside it says how much. A sun means that the Mac stays awake with the lid closed.

## Who has the light

- A page says which button is its main one with `btn primary`. The first panel that has one gets the light. In a card, a
  row or a list of chats no main button is lit, because no row is more important than the next.
- **Start all** has the light on the Overview while something is off.
- What waits for you goes before all that: an alert, an agent that waits for your answer, a message that couldn't be
  sent, a button that asks once more. While it is there, every other main button is quiet.
- What you chose isn't lit: a page, a tab, a chat, a switch that is on. It says where you are, not where to look. Its
  words are in ink, on a fill.
- In a graph the light is on the first line, and in the benchmark on the fastest run. The others are told apart by two
  greys and four kinds of line, so they also differ on paper.

## The tones

They stand at the top of `ui/style.css` and nowhere else. Everything takes them from there, with `var(--ink)`.

| Tone | Night | Day | What it is for |
|---|---|---|---|
| `--ink` | `#f2f2f2` | `#121212` | words, and what is lit |
| `--soft` | `#b4b4b4` | `#3a3a3a` | second words: hints, names of facts, times |
| `--halo` | `#808080` | `#565656` | marks that have to be seen, such as an empty ring or a bar. Never words |
| `--line` | `rgba(255, 255, 255, .34)` | `rgba(0, 0, 0, .5)` | the edge of what you can press or write in, and a scroll bar |
| `--hairline` | `rgba(255, 255, 255, .14)` | `rgba(0, 0, 0, .14)` | between rows, round a plate, the grid of a graph |
| `--fill` | `rgba(255, 255, 255, .09)` | `rgba(0, 0, 0, .06)` | under the pointer, behind what you chose, in a quiet button |
| `--room` | `#1a1a1a` | `#d6d6d6` | the ground |
| `--plate` | `#121212` | `#eeeeee` | what lies on the ground, and the words on something lit |

Words have a contrast of at least 4.5 to 1 on every ground, and marks and edges 3 to 1. That is what
[WCAG](https://www.w3.org/TR/WCAG22/#contrast-minimum) asks for.

## Sizes

| | |
|---|---|
| The name of a page | Italiana, 28 pixels. Below that its thin strokes vanish |
| The name of a panel or a card | 16 |
| Words | 14, and second words 13. Nothing is smaller |
| Numbers that stand alone | 24 |
| Weight | 400, and 500 for what counts. Nothing is heavier |
| Buttons and fields | 36 high |
| Corners | 18 for a plate, 14 for code, 8 for something small. Buttons are round |

## When you add something

1. Take the tones from `var(--ink)` and the other seven. Don't write a colour anywhere else.
2. Give what can be on, off or in trouble one of the four signs, and a word beside it.
3. Give a panel one `btn primary` at most, for what most people come to do there.
4. Look at it by night, by day, and in a window 760 pixels wide. That is as narrow as it gets.
5. Then half close your eyes. What you still see first has to be what matters most.

`tests/test_design.py` compares the tones above with the stylesheet, measures their contrast, and finds a colour, a small
size or a shadow that slipped in. `tests/smoke/window.mjs` opens every page in a real browser and counts the lights.

## The pictures and the typefaces

`app/icon.png` shows Brumesse from the side, dark in front of a bright wall, with her small light. `app/make_icon.py`
makes the window's small picture and the shapes for the menu bar from it.

[Italiana](https://fonts.google.com/specimen/Italiana) is by Santiago Orozco, and
[Hanken Grotesk](https://github.com/marcologous/hanken-grotesk) by the Hanken Grotesk project. Both are free under the
SIL Open Font License, which lies beside them in `ui/fonts/`. Italiana is there complete and only packed, because a
changed copy may not carry its name.
