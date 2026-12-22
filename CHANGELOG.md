# Changelog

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
