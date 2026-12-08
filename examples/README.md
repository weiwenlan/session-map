# Demo conversation

A fictional Copilot CLI conversation: moving a WordPress blog to Astro on Cloudflare Pages. It has twelve turns, in English ([`blog-migration-en/`](blog-migration-en/)) and in Chinese ([`blog-migration-zh/`](blog-migration-zh/)). The GIFs and screenshots in the README were built from it.

It is written to show what the page does with a realistic conversation:
- options the AI offered that were never taken up (site search, responsive images, the old comments);
- a side question (moving the domain) and a return to the main topic;
- files written along the way;
- dated to-dos and a decision still open.

None of it was part of the [evaluation](../docs/EVALUATION.md).

## Build the page yourself

The quality build of this demo cost 259 credits in English and 282 in Chinese, and took 6–7 minutes. It runs in a scratch Copilot home, so your own conversations are not touched.

macOS / Linux, from the plugin folder:

```shell
H="$(mktemp -d)"; S=00000000-0000-4000-8000-00000000d0b1
mkdir -p "$H/session-state/$S" && cp examples/blog-migration-en/events.jsonl "$H/session-state/$S/"
COPILOT_HOME="$H" python3 engine/sd.py on "$S"
```

Windows (PowerShell):

```powershell
$H = Join-Path $env:TEMP "sm-demo"; $S = "00000000-0000-4000-8000-00000000d0b1"
New-Item -ItemType Directory -Force "$H\session-state\$S" | Out-Null
Copy-Item examples\blog-migration-en\events.jsonl "$H\session-state\$S\"
$env:COPILOT_HOME = $H; py -3 engine\sd.py on $S
```

The Outputs section lists only files that exist on disk. To see it filled, first create the five files the conversation wrote: `~/acme-blog/scripts/wp-to-md.mjs`, `~/acme-blog/src/components/ImageGrid.astro`, `~/acme-blog/src/components/Comments.astro`, `~/acme-blog/public/_redirects` and `~/acme-blog/CUTOVER.md`. Their contents do not matter.
