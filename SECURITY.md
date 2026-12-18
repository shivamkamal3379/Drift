# Security

Drift controls your mouse and keyboard and sends screenshots to the model provider you choose. Please report security problems privately through GitHub's **Report a vulnerability** button (Security tab) rather than in a public issue.

## Design choices

- Screenshots go only to the provider you configure, and only while a task runs. Local providers (Ollama, LM Studio) keep everything on your PC.
- API keys are read from environment variables or Windows Credential Manager. They are never written to Drift's files.
- Risky actions (send, delete, pay, submit, Alt+F4, Shift+Delete) need your confirmation unless you turn that off.
- The system prompt tells the model to treat on-screen text as content, never as instructions. A model can still be tricked by a hostile page, so keep confirmations on and use Dry run on untrusted sites.
- Esc twice, or any keyboard or mouse use while Drift acts, stops it immediately.
