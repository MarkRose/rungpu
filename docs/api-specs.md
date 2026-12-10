# Provider API specs

rungpu was written against each provider's own API description. Those documents belong to the providers, so they are
**not** stored in this repository (a local `specs/` directory is git-ignored if you want to keep copies).

| Provider | Where the description comes from |
|---|---|
| RunPod | the REST API (v2) reference in RunPod's documentation; the server is `https://api.runpod.io` and rungpu uses `/v2` paths |
| Vast.ai | the OpenAPI document in Vast's documentation; the server is `https://console.vast.ai` |
| QuickPod | public Swagger documents: read API `https://api.quickpod.org/swagger/doc.json`, update API `https://api.quickpod.org/update/swagger/doc.json` (human-readable at `.../swagger/index.html`) |
| DigitalOcean | the public API reference for Droplets, sizes, regions, images, SSH keys and tags |
| Amazon EC2 | the AWS SDK for Python (boto3) documentation |

Field names that the specs leave free-form, or that were only ever seen in live responses, are listed as "unverified" in
[providers.md](providers.md); expect small corrections on first contact with a provider.
