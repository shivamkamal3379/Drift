# Security

Drift controls your mouse and keyboard and sends screenshots to the model provider you choose. Please report security problems privately through GitHub's **Report a vulnerability** button (Security tab) rather than in a public issue.

## Design choices

- Screenshots go only to the provider you configure, and only while a task runs. Local providers (Ollama, LM Studio) keep everything on your PC.
- Speech is recognized on your PC. Sound is kept in memory only while you talk and is never written to disk or sent. The microphone is open only while the island shows the waveform, and in that time the island stays visible over full-screen apps too.
- With "Keep listening" on (the default), a click opens the microphone until the next click, until you say "stop listening", or until the PC is locked. Anything it understands as speech is sent to the model as text with a screenshot. Approving a risky action always takes a click or Enter: a voice can decline, never allow.
- The voice model is downloaded from a fixed revision on Hugging Face and rejected if its SHA-256 sum differs.
- API keys come from environment variables, the `.env` file or Windows Credential Manager. The setup window saves them to `.env` in the Drift folder as plain text; that file is git-ignored. To keep a key encrypted instead, enter it in Settings, which uses Credential Manager when `.env` has no key for that provider.
- Risky actions need your confirmation unless you turn that off: buttons that send, delete, pay or submit, Enter in chat, mail and terminal windows, Delete in File Explorer and mail, Alt+F4, and opening programs by path or commands. This works from what the model says it is clicking and from the window in front, so treat it as a safety net, not a guarantee.
- Never typing passwords, card numbers or codes is an instruction to the model, not something the code can enforce.
- The system prompt tells the model to treat on-screen text as content, never as instructions. A model can still be tricked by a hostile page, so keep confirmations on and use Dry run on untrusted sites.
- Esc twice stops Drift at any moment. Using the mouse or keyboard stops it while it is clicking or typing; while the model thinks you can use them freely.
