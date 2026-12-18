# Running the eval on a local open-weight model

These steps run the 100 test cases through an open-weight model on your own Mac, using Ollama.
Nothing is sent to an API, nothing costs money and no case data leaves the computer.

The steps assume a Mac with VS Code and the Ollama app installed. The model is `gemma4:e4b`,
Google's Gemma 4 model built for laptops and phones. An Intel Mac runs models on its processor
only, so the run is slow: the larger `gemma4:12b` did not finish one case in 15 minutes on a
6-core Intel MacBook Pro. The full run is 275 model calls (v3 skips the model on leads that fail the data checks) and takes hours. Step 5 measures the
real speed on your machine before you start it.

Type each command in the VS Code terminal inside the project folder and press Return after
each one. Every Python command starts with `.venv/bin/python`, so you never need to "activate"
anything.

## 1. Open the project folder in VS Code

1. Get the project. In the terminal run
   `git clone https://github.com/smquadrat/ai-lead-router-eval.git`, or on GitHub choose Code,
   then Download ZIP, and double-click the zip in Finder.
2. In VS Code, choose File, then Open Folder, select the `ai-lead-router-eval` folder (or
   `ai-lead-router-eval-main` if you downloaded the zip) and click Open.
3. Choose Terminal, then New Terminal. A panel opens at the bottom of the window.
4. Check you are in the right folder:

   ```bash
   pwd
   ```

   The line it prints must end with `/ai-lead-router-eval` (or `/ai-lead-router-eval-main`).

## 2. Set up Python (about 3 minutes, once)

```bash
python3 --version
```

You need Python 3.10 or newer. If it prints `Python 3.9.x` or says the command is not found,
install the latest Python from https://www.python.org/downloads/macos/, then open a new VS Code
terminal.

Then create the project's own Python and install what it needs:

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
```

The second command ends with `Successfully installed ...` or `Requirement already satisfied`
if it was done before. If the `.venv` folder already exists and step 3 passes, you can skip both.

## 3. Check the code works (under a minute)

```bash
.venv/bin/python -m pytest -q
```

The last line should say something like `241 passed, 2 skipped` and must not contain the word
`failed`. These tests do not use the model.

## 4. Download the model (about 10 minutes, once)

Make sure the Ollama app is open (its llama icon is in the menu bar), then:

```bash
ollama pull gemma4:e4b
```

It downloads about 7 GB and ends with `success`.

## 5. Run the readiness check (about 10 to 30 minutes)

```bash
.venv/bin/python -m evals.run_eval --mode ollama --model gemma4:e4b --check
```

This loads the model, confirms Ollama returns answers in the required JSON format, compares two
CPU thread settings and keeps the faster one, then times three real cases. The output looks
like this; your numbers will differ:

```
OK   Ollama is running: version 0.40.21
OK   Model is installed: gemma4:e4b (digest 1a2b3c4d5e6f)
OK   JSON format is enforced: a prompt asking for prose still came back as schema-shaped JSON
OK   Speed with 6 threads: reads 60 tokens/s, writes 9.0 tokens/s
OK   Speed with 12 threads: reads 55 tokens/s, writes 7.5 tokens/s
Using 6 threads, the faster setting on this computer.
OK   Case CASE-001 (v2 policy-grounded): 160s (includes model load), valid answer that matches the label
OK   Case CASE-002 (v2 policy-grounded): 70s, valid answer that matches the label
OK   Case CASE-003 (v1 zero-shot): 30s, valid answer that matches the label

Estimated time for the full run (100 cases x 2 prompt variants = 200 calls): about 2 h 10 min.
READY. Start the full run with:
  caffeinate -i .venv/bin/python -m evals.run_matrix --mode ollama --models gemma4:e4b --threads 6 --update-readme
```

"Does not match the label" is fine here: that is the model getting a case wrong, which is what
the run measures. Any line starting with `FAIL` needs fixing first; see the table at the end.

## 6. Start the full run (hours)

1. Plug the Mac into power.
2. Keep the lid open. The screen can go dark, but closing the lid puts the Mac to sleep and
   pauses the run.
3. Copy the command from the last line of the check and run it. It looks like this, with the
   thread number the check chose:

   ```bash
   caffeinate -i .venv/bin/python -m evals.run_matrix --mode ollama --models gemma4:e4b --threads 6 --update-readme
   ```

`caffeinate -i` stops the Mac from sleeping while the command runs. You will see one line per
model call, with the time left:

```
[57/200] v1 zero-shot CASE-057 MATCH (41s, about 2 h 05 min left)
```

`MATCH` and `MISS` say whether the routing matched the label. `ERROR` means the answer was not
valid after a retry; a few of these are part of the result. Light use of the Mac is fine; heavy
apps slow the run down.

## 7. If the run stops

Run exactly the same command again. Every finished call is saved in the `eval_checkpoints`
folder, so the run continues where it stopped and the first line says how many calls it is
reusing. This works after Control-C, closing VS Code, a restart or Ollama quitting. To throw
the saved calls away and start over, add `--fresh` to the command.

## Adding v3 after an earlier run

If you already finished a full run before v3 existed, you only need the v3 calls. Run the same
command as before (press the up arrow in the terminal to find it):

```bash
caffeinate -i .venv/bin/python -m evals.run_matrix --mode ollama --models gemma4:e4b --update-readme
```

The first lines should say `Resuming: 200 of 275 model calls were finished earlier`. The v1
and v2 answers come from `eval_checkpoints/`, so only the 75 v3 calls run, about 20 to 40
minutes on a 6-core Intel Mac. If it says 0 of 275 instead, the saved answers are not in this
folder; the run still works but takes the full time.

## 8. What you get

When the run finishes it prints a results table, then `README.md live results table updated.`

| File | What it is |
| --- | --- |
| `reports/runs/ollama__gemma4-e4b.html` | The full report. In VS Code, right-click it, choose Reveal in Finder and double-click it to open it in a browser. |
| `reports/results/ollama__gemma4-e4b.json` | The same numbers in machine-readable form. |
| `reports/model_matrix.md` and `reports/model_matrix.html` | The comparison table. |
| `README.md` | The table between the `LIVE_RESULTS` markers now holds the results. |
| `eval_traces.db` and `eval_checkpoints/` | Raw traces of every call. They stay on your computer and are not uploaded to GitHub. |

The published rules report, `reports/benchmark_report.html`, is not changed. To publish,
commit the files in the table (not the traces) in VS Code's Source Control panel and push.

## When something goes wrong

| Message | What to do |
| --- | --- |
| `Cannot reach Ollama at http://127.0.0.1:11434` | Open the Ollama app, wait for the menu bar icon and run the command again. |
| `Model 'gemma4:e4' is not installed in Ollama, but gemma4:e4b is` | Use the exact name it gives. |
| `FAIL JSON format is enforced` | Ollama is ignoring the output format. Install the current app from https://ollama.com/download over the old one (not through Homebrew) and repeat step 5. |
| `Ollama did not answer within 1800s` | The model is too slow on this computer. The check prints a smaller model to try. |
| `No module named ...` | Repeat step 2. |
| `Stopping: 3 consecutive failed calls` | Ollama closed or the Mac slept. Open Ollama and run the same command again; it resumes. |
| The fans run constantly and the Mac is slow | Normal for this workload. Stop with Control-C and resume later if you need the Mac. |

## Technical notes

- Each call goes to Ollama's local API (`/api/chat`) with the `RoutingDecision` JSON schema as
  the required output format, temperature 0, a fixed seed, an 8,192-token context and an
  explicit CPU thread count (`num_thread`; one per physical core unless `--threads` says
  otherwise). The answer is still checked against the full schema, with one retry.
- The policy-grounded prompt is about 2,500 tokens, most of it the policy text and it is the
  same for every case. Ollama can often reuse that part from its cache, so later calls are
  usually faster than the first.
- The checkpoint key includes a hash of the prompt and policy, so editing either one means old
  saved answers are not reused.
- Latency in these reports is this computer's speed. It is not comparable to a hosted API and
  the latency and cost release gates are shown as not judged for local runs.
