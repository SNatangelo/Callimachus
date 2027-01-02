# Provider data use and training

Public sources first reviewed on **13 November 2026**, with changed links checked
on **19 November 2026**. This reference documents the
short notices in the Jury chooser; it does not attest to an account's current
consent, billing tier, contract or region. Callimachus does not read or change
these preferences. Authentication and a successful model check do not establish
a provider's data-use policy.

Each provider card groups its training notice and any link in a single box.
Green describes a published training exclusion, yellow describes conditions
that vary by account, settings, plan or model, and red is reserved for confirmed
training without an opt-out. Unverified or operator-managed cases are neutral.
A documented online control opens directly where available. Other links are
labelled as policy or instructions and open the relevant public source. Some services
offer their control only inside their native client, or require an organization
owner. A browser may be signed in to a different account from the CLI: use the
account associated with the configured provider.

## Native account clients

| Provider | Notice scope and action |
| --- | --- |
| ChatGPT / Codex CLI | Personal-account training depends on ChatGPT data controls. Business plans normally exclude training. **Privacy** opens ChatGPT data controls. Codex also has a separate **Include environments** preference for full environments. [Codex policy](https://help.openai.com/en/articles/11369540-using-codex-with-your-chatgpt-plan), [data controls and exceptions](https://help.openai.com/en/articles/5722486-how-your-data-is-used-to-improve-model-performance). |
| Claude / Claude Code | Personal plans follow the account's model-improvement choice; commercial terms normally exclude training, with explicit sharing and feedback exceptions. **Privacy** opens the account controls. [Official data policy](https://code.claude.com/docs/en/data-usage). |
| Gemini / Antigravity CLI | Account **Enable Telemetry** controls interaction sharing for service/model improvement. The CLI choice is account-backed, not a local JSON preference. **Privacy help** opens instructions for the native settings; it does not claim a web toggle exists. [CLI settings](https://antigravity.google/docs/settings#ai-credits-and-feedback), [terms](https://antigravity.google/terms). |
| Gemini CLI | Terms depend on authentication and the Google service used. Use the CLI's supported privacy controls and applicable terms; a paid ChatGPT/Claude account or unrelated Google plan proves nothing about this route. **Privacy help** opens the official authentication/privacy matrix. [Official matrix](https://geminicli.com/docs/resources/tos-privacy/). |
| OpenCode CLI | This backend admits **OpenCode Go**. Training and retention vary by its selected model, including contributor/free-model exceptions. **Data policy** opens the Go privacy table. [Go policy](https://opencode.ai/docs/console/go/#privacy). |

## API providers

| Provider | Published rule and action |
| --- | --- |
| OpenAI API | Inputs and outputs are not used for training by default. Organization/project owners can opt in to sharing. **Privacy** opens the API organization's sharing controls, separate from ChatGPT controls. [API data policy](https://developers.openai.com/api/docs/guides/your-data), [sharing controls](https://help.openai.com/en/articles/10306912-sharing-feedback-evaluation-and-fine-tuning-data-and-api-inputs-and-outputs-with-openai). |
| Anthropic API | Commercial inputs/outputs are not used for training by default; explicit sharing or feedback can change the applicable treatment. **Data policy** opens the commercial policy rather than promising a universal opt-out switch. [Commercial policy](https://privacy.claude.com/en/articles/7996868-is-my-data-used-for-model-training). |
| DeepSeek | The privacy policy permits data use for model development/training. The notice does not claim that the configured account has opted out. **Data policy** opens the policy and available rights/contact instructions. [Policy](https://cdn.deepseek.com/policies/en-US/deepseek-privacy-policy.html). |
| Gemini API | Paid-service prompts/responses are not used for product/model improvement. The paid data-use terms also apply to users in the EEA, Switzerland and UK even for unpaid quota; elsewhere unpaid services may use content. The UI cannot determine billing or region and shows the conditions. **Data policy** opens the terms. [Terms](https://ai.google.dev/gemini-api/terms#data-use-paid). |
| GLM / ZhipuAI | The configured service is mainland **BigModel**, not the distinct global Z.ai service. No sufficiently clear applicable API non-training commitment was verified; the notice says unverified. **Data policy** opens BigModel's policy. [Policy](https://docs.bigmodel.cn/cn/terms/privacy-policy). |
| Grok / xAI API | API inputs/outputs are not used for training without explicit permission. **Data policy** opens the API security FAQ; consumer Grok preferences are not substituted for the API policy. [API FAQ](https://docs.x.ai/developers/faq/security). |
| Groq | Inputs/outputs cannot be used for training unless the customer explicitly permits or instructs it. The card opens the [service agreement](https://console.groq.com/docs/legal/services-agreement). [Data controls](https://console.groq.com/docs/your-data) govern retention separately. |
| Mistral | API/Studio data-sharing choices, contract and selected model matter, including Labs/Preview exceptions. The card opens the [instructions](https://help.mistral.ai/en/articles/455207-can-i-opt-out-of-my-input-or-output-data-being-used-for-training) for **Privacy → Anonymous improvement data** in the workspace administration area. [Commercial terms](https://legal.mistral.ai/terms/commercial-terms-of-service/). |
| OpenCode Zen | Model/provider-specific privacy rules include free/contributor exceptions. **Data policy** opens the current model privacy table. [Model policies](https://opencode.ai/docs/console/models/#privacy). |
| OpenRouter | OpenRouter's own non-training statement does not guarantee the upstream model provider's practices. Model, provider and routing choices matter. **Training settings** opens [Settings → Privacy](https://openrouter.ai/settings/privacy). [Policy](https://openrouter.ai/privacy/), [instructions](https://openrouter.ai/support#privacy-and-data-logging). |
| TypeSafe AI | The policy excludes training/fine-tuning on submitted prompts and other inputs. This does not establish zero retention. **Data policy** opens the policy. [Policy](https://typesafe.ai/legal/privacy-policy). |

## Local and custom routes

- **Ollama:** Ollama says it cannot see local prompts/responses and does not train
  on content processed by its cloud service. **Data policy** opens its
  [policy](https://ollama.com/privacy). A custom host's operator is not covered by
  that assurance.
- **FreeToken:** this card connects to a configurable local service, which may use
  an upstream model provider. Training depends on that service's actual route.
- **Host integration:** an external command determines the recipient. Callimachus
  cannot infer a training policy from the command's name.
- **OpenAI-compatible and custom Anthropic/Ollama endpoints:** when a staged
  endpoint is not the recognized standard service, the card replaces the named
  provider's assurance and account-control link with custom-operator guidance.
  Endpoint credentials and arbitrary user URLs are never used as privacy links.
- FreeToken, host and custom routes show operator guidance without a provider link.

No notice is a promise that data is never transmitted, stored, reviewed for
safety or processed by another service. Training consent and retention are
separate. Public policies can change; review their current version using the
card action before relying on them for an account or contract.
