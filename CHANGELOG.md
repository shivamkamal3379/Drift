# Changelog

## 0.4.0

**New**
- Click once and keep talking: the microphone stays on after each request until you click the island again (or press Ctrl+Shift+Space, or say "stop listening"). The island shows a small waveform the whole time.
- Talk while it works: "also do this" is added to the task, "stop" stops it at once.
- Talk that isn't meant for Drift is ignored and not kept in the history.
- Settings > "Keep listening after each request" turns this off.

**Safer**
- When a word is unclear and might mean delete, send or buy, Drift asks what you meant instead of guessing. Approval prompts show what it heard.
- A voice can decline an approval, but only a click or Enter allows one.
- The microphone goes off when you lock the PC.

## 0.3.0

**New**
- Drift hears you itself: speech is recognized on your PC with Whisper, in many languages. The Windows dictation window no longer appears. The installer fetches the model once (about 250 MB).
- Your words appear in the island while you speak, and the waveform follows your real voice.
- The orb keeps moving gently at rest, and the island is slimmer while it works.

- Drift answers in English whatever language you speak. Settings > "Drift answers in" changes that; empty means your own language.
- Misheard words no longer stop it: it takes the most likely meaning and tells you what it assumed.

**Faster**
- The request starts about a second sooner after you stop talking.
- Pages and apps are waited for by watching the screen, instead of fixed waits and extra "still loading" steps.
- What Drift is about to do shows about a second earlier, while the model is still writing.

## 0.2.0

**New**
- Talk to Drift while it works: it pauses, takes your correction and goes on.
- Follow-ups ("play the second one") know your last few requests.
- Guide mode walks you through a task one step at a time and waits for you.
- Apps, folders, sites and searches open instantly, without a model.
- Setup proves the model can see pictures, and can list the models your provider or local server offers.
- Long answers fit and can be copied. ↑ recalls earlier requests. Starting Drift again opens the island.
- The island hides for full-screen apps and follows resolution and scaling changes.

**Better**
- At rest Drift uses under 1% of a CPU core, down from 37%.
- Steps wait for the screen to settle instead of a fixed time, and screenshots take half as long.
- Asks before pressing Enter in chat, mail and terminal windows and before opening programs by path or running commands, and before Delete in File Explorer and mail; asks less about harmless buttons like "Sort order".

**Fixed**
- Moving the mouse while the model was thinking stopped the task.
- Odd model output, a crashed model session or a brief network outage ended the task.
- A Claude process could keep running after Drift quit or crashed.
- When another app held Ctrl+Space, the talk shortcut stopped working and the fallback was saved as your setting.
- After you allowed an action, it could click whatever had appeared at that spot meanwhile. Now it looks again first.
- Typing by hand while Drift listened could run a half-typed request.
- "Type a thank you email to Rahul", "open resume.pdf" and "press the submit button" were taken literally.
- A new key saved in Settings was ignored when `.env` already had one.
- With several monitors, Drift could look at the wrong one.
- OpenAI models that only accept `max_completion_tokens`.

## 0.1.0

First release: the island, voice and typing, three modes, the Claude Code CLI and API providers, one-line install.
