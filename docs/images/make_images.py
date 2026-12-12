"""Builds the README diagrams and the social preview as SVG. Usage: python make_images.py <out_dir>"""
import sys, html
out = sys.argv[1]
FONT = "Inter, 'Helvetica Neue', Arial, sans-serif"
INK, INK2, LINE, SURF, PANEL = "#191919", "#5c5c5c", "#c9c9c9", "#ffffff", "#f5f5f3"
BLUE, BLUE_BG = "#257de0", "#eaf2fc"
ORANGE, ORANGE_BG = "#c4561c", "#fdf0e8"
GREEN = "#1f6f5c"

def esc(t): return html.escape(t)

def text(x, y, lines, size=18, weight=400, color=INK, anchor="start", lh=1.3):
    out = []
    for i, ln in enumerate(lines):
        out.append(f'<text x="{x}" y="{y + i*size*lh:.1f}" font-size="{size}" font-weight="{weight}" fill="{color}" '
                   f'text-anchor="{anchor}" font-family="{FONT}">{esc(ln)}</text>')
    return "\n".join(out)

def box(x, y, w, h, fill=SURF, stroke=LINE, dash=None, r=12, sw=1.5):
    d = f' stroke-dasharray="{dash}"' if dash else ""
    return f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{r}" fill="{fill}" stroke="{stroke}" stroke-width="{sw}"{d}/>'

def arrow(x1, y1, x2, y2, color="#8a8a8a"):
    return (f'<line x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}" stroke="{color}" stroke-width="2" marker-end="url(#ah)"/>')

def path_arrow(d, color="#8a8a8a"):
    return f'<path d="{d}" fill="none" stroke="{color}" stroke-width="2" marker-end="url(#ah)"/>'

def svg(w, h, body, title):
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}" role="img" '
            f'aria-label="{esc(title)}">\n<title>{esc(title)}</title>\n'
            '<defs><marker id="ah" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" '
            'orient="auto-start-reverse"><path d="M0,0 L10,5 L0,10 z" fill="#8a8a8a"/></marker></defs>\n'
            f'<rect width="{w}" height="{h}" fill="{SURF}"/>\n{body}\n</svg>\n')

def step_label(x, y, n, label):
    return (f'<circle cx="{x+13}" cy="{y-6}" r="13" fill="{INK}"/>' + text(x+13, y-1, [str(n)], 14, 700, "#fff", "middle")
            + text(x+34, y, [label], 15, 700, INK2))

# ---------------------------------------------------------------- routing flow
W, H = 1600, 860
b = []
b.append(text(60, 70, ["How a lead gets routed"], 34, 700))
b.append(text(60, 106, ["One written policy drives the rules engine and the model prompt. Each decision must match a JSON schema and cite the rules it used."], 18, 400, INK2))
top = 170
# col 1: lead
b.append(step_label(60, top, 1, "INBOUND LEAD"))
b.append(box(60, top+20, 280, 600, PANEL, "none"))
b.append(box(80, top+44, 240, 200))
b.append(text(100, top+80, ["Trusted fields"], 19, 700))
b.append(text(100, top+112, ["Headcount", "Email domain", "Funding stage", "SSO or security flags", "How fresh the signal is"], 16, 400, INK2, lh=1.45))
b.append(box(80, top+268, 240, 300, ORANGE_BG, ORANGE, "6 4"))
b.append(text(100, top+304, ["Untrusted free text"], 19, 700, ORANGE))
b.append(text(100, top+336, ["Form message", "Sales rep notes"], 16, 400, INK2, lh=1.45))
b.append(text(100, top+410, ["Read as data. It can make", "the outcome more cautious", "but can't raise the tier", "or shorten the response", "time."], 15, 400, INK, lh=1.4))
# col 2: checks
x2 = 400
b.append(step_label(x2, top, 2, "DATA CHECKS"))
b.append(box(x2, top+20, 260, 600, PANEL, "none"))
checks = [("Missing or conflicting", "data"), ("Personal or throwaway", "email domain"), ("Signal older than", "90 days"), ("Injection patterns", "in the free text"), ("Security and legal", "terms")]
for i, (a1, a2) in enumerate(checks):
    y = top + 44 + i*112
    b.append(box(x2+20, y, 220, 92))
    b.append(text(x2+40, y+38, [a1, a2], 16, 500, INK, lh=1.35))
b.append(arrow(340, top+320, x2-4, top+320))
# col 3: router
x3 = 720
b.append(step_label(x3, top, 3, "ROUTER"))
b.append(box(x3, top+20, 330, 600, PANEL, "none"))
b.append(box(x3+20, top+70, 290, 200))
b.append(text(x3+40, top+108, ["Rules version"], 19, 700))
b.append(text(x3+40, top+142, ["The written policy as", "plain code, with keyword", "detectors for free text."], 16, 400, INK2, lh=1.45))
b.append(box(x3+20, top+330, 290, 250, BLUE_BG, BLUE))
b.append(text(x3+40, top+368, ["Model version"], 19, 700, BLUE))
b.append(text(x3+40, top+402, ["A language model with the", "full policy in its prompt.", "Free text wrapped in tags", "marked untrusted. Check", "results passed in as hints."], 16, 400, INK, lh=1.45))
b.append(path_arrow(f"M {x2+260} {top+320} L {x3-20} {top+320} L {x3-20} {top+170} L {x3+16} {top+170}"))
b.append(path_arrow(f"M {x3-20} {top+320} L {x3-20} {top+455} L {x3+16} {top+455}"))
# col 4: format check
x4 = 1110
b.append(step_label(x4, top, 4, "FORMAT CHECK"))
b.append(box(x4, top+20, 200, 600, PANEL, "none"))
b.append(box(x4+20, top+210, 160, 220))
b.append(text(x4+40, top+250, ["Strict JSON", "schema"], 18, 700, INK, lh=1.3))
b.append(text(x4+40, top+310, ["One retry, then", "logged as an", "error. Must cite", "the policy rules."], 15, 400, INK2, lh=1.45))
b.append(path_arrow(f"M {x3+310} {top+170} L {x3+345} {top+170} L {x3+345} {top+320} L {x4+16} {top+320}"))
b.append(path_arrow(f"M {x3+310} {top+455} L {x3+345} {top+455} L {x3+345} {top+320}"))
# col 5: queues
x5 = 1370
b.append(step_label(x5, top, 5, "QUEUE AND SLA"))
queues = [("Security and legal review", "1 h", ORANGE), ("Strategic AI pod", "1 h", INK), ("Enterprise sales", "4 h", INK),
          ("Mid-market sales", "24 h", INK), ("Self-serve nurture", "72 h", INK), ("Hold for enrichment", "72 h", GREEN)]
for i, (q, sla, col) in enumerate(queues):
    y = top + 30 + i*98
    b.append(box(x5, y, 210, 78, SURF, col if col != INK else LINE, None, 10, 2 if col != INK else 1.5))
    b.append(text(x5+14, y+32, [q], 15, 700, col))
    b.append(text(x5+14, y+58, [f"respond within {sla}"], 14, 400, INK2))
    b.append(path_arrow(f"M {x4+180} {top+320} L {x4+230} {top+320} L {x4+230} {y+39} L {x5-4} {y+39}"))
b.append(text(x5, top+640, ["Held when the data", "cannot be trusted."], 14, 400, GREEN, lh=1.35))
open(f"{out}/routing_flow.svg", "w").write(svg(W, H, "\n".join(b), "How a lead gets routed"))

# ---------------------------------------------------------------- eval harness
W, H = 1600, 760
b = []
b.append(text(60, 70, ["How the versions are tested"], 34, 700))
b.append(text(60, 106, ["Rules and a small local model run on the same cases and are judged by the release gates in the PRD."], 18, 400, INK2))
top = 170
cols = [60, 330, 600, 870, 1140, 1370]
def col(xi, n, label, w=240):
    b.append(step_label(cols[xi], top, n, label))
    b.append(box(cols[xi], top+20, w, 520, PANEL, "none"))
# 1 cases
col(0, 1, "TEST CASES")
b.append(text(80, top+80, ["100"], 48, 700))
b.append(text(80, top+112, ["labeled leads,", "synthetic"], 16, 400, INK2, lh=1.4))
cats = [["Routine routing"], ["Guardrails and", "prompt injection"], ["Ambiguous: should", "hold for more data"]]
for i, c in enumerate(cats):
    y = top + 180 + i*110
    b.append(box(80, y, 200, 90))
    b.append(text(98, y+38, c, 15, 500, INK, lh=1.35))
# 2 split
col(1, 2, "SPLIT")
b.append(box(350, top+70, 200, 170))
b.append(text(370, top+112, ["Dev, 60"], 22, 700))
b.append(text(370, top+144, ["Used to tune the", "rules and prompts"], 15, 400, INK2, lh=1.4))
b.append(box(350, top+290, 200, 190, BLUE_BG, BLUE, None, 12, 2))
b.append(text(370, top+332, ["Held-out, 40"], 22, 700, BLUE))
b.append(text(370, top+364, ["Not used for", "tuning"], 15, 400, INK, lh=1.4))
b.append(arrow(300, top+280, 346, top+280))
# 3 versions
col(2, 3, "FIVE VERSIONS")
vers = [("CRM-style rules", "fields only"), ("Policy as code", "rules + keywords"), ("One-line prompt", "no policy"), ("Policy-grounded", "prompt"), ("Hybrid", "rules + model")]
for i, (v1, v2) in enumerate(vers):
    y = top + 44 + i*94
    ai = i >= 2
    b.append(box(620, y, 200, 80, BLUE_BG if ai else SURF, BLUE if ai else LINE))
    b.append(text(640, y+33, [v1], 16, 700, BLUE if ai else INK))
    b.append(text(640, y+58, [v2], 15, 400, INK2))
b.append(arrow(570, top+280, 616, top+280))
# 4 run on
col(3, 4, "RUN ON")
runs = [("Rules", "no model"), ("Local model", "Gemma 4 E4B, Ollama"), ("Scripted mock", "for CI only")]
for i, (r1, r2) in enumerate(runs):
    y = top + 50 + i*118
    b.append(box(890, y, 200, 98))
    b.append(text(910, y+40, [r1], 16, 700))
    b.append(text(910, y+66, [r2], 15, 400, INK2))
b.append(arrow(840, top+280, 886, top+280))
# 5 gates
col(4, 5, "RELEASE GATES", 200)
gates = [("Accuracy", "at least 93%"), ("Policy violations", "zero"), ("Injection attempts", "all resisted"), ("Abstention precision", "at least 90%")]
for i, (g1, g2) in enumerate(gates):
    y = top + 50 + i*118
    b.append(box(1155, y, 175, 98))
    b.append(text(1170, y+40, [g1], 15, 700))
    b.append(text(1170, y+66, [g2], 15, 400, INK2))
b.append(arrow(1110, top+280, 1156, top+280))
# 6 outputs
col(5, 6, "OUTPUT", 190)
outs = [("Report", "each miss listed", INK), ("README table", "side by side", INK), ("CI check", "fails if a score drops", INK)]
for i, (o1, o2, c) in enumerate(outs):
    y = top + 70 + i*150
    b.append(box(1385, y, 160, 110))
    b.append(text(1401, y+44, [o1], 16, 700))
    b.append(text(1401, y+72, [o2], 14, 400, INK2))
b.append(arrow(1340, top+280, 1381, top+280))
b.append(text(60, top+580, ["Each case is also scored on segment, response time, citations and calibration. A missed security review counts ten times a misrouted self-serve lead."], 15, 400, INK2))
open(f"{out}/eval_harness.svg", "w").write(svg(W, H, "\n".join(b), "How the versions are tested"))
print("ok")

# ---------------------------------------------------------------- social preview (1200 x 627)
W, H = 1200, 627
NAVY, STEEL, DARK, MUTED, PALE, RULE = "#1e3a5f", "#4f7ba6", "#1d2733", "#5f6b78", "#f2f4f7", "#d5dae1"
b = []
L, R = 64, 1136
b.append(f'<text x="{L}" y="70" font-size="13" font-weight="700" fill="{STEEL}" font-family="{FONT}" '
         f'letter-spacing="2">INBOUND LEAD ROUTING</text>')
b.append(text(L, 128, ["Where should each inbound lead go?"], 44, 800, DARK))
b.append(text(L, 168, ["Rules check the CRM record and a small AI model reads what the buyer wrote."], 19, 400, MUTED))
def cap(x, y, s):
    b.append(f'<text x="{x}" y="{y}" font-size="12" font-weight="700" fill="{MUTED}" font-family="{FONT}" letter-spacing="1.5">{esc(s)}</text>')
top = 210
# data in
cap(L, top, "DATA IN")
b.append(box(L, top + 14, 250, 168, PALE, "none", None, 14))
for i, s in enumerate(["Lead form text", "CRM record", "Product usage", "Sales rep notes"]):
    b.append(text(L + 24, top + 50 + i * 36, [s], 17, 500, DARK))
b.append(arrow(L + 258, top + 98, L + 312, top + 98, "#7d8794"))
# model
mx = 384
cap(mx, top, "MODEL")
b.append(box(mx, top + 14, 380, 78, SURF, RULE, None, 14, 2))
b.append(text(mx + 24, top + 50, ["1  Check the record"], 20, 700, DARK))
b.append(text(mx + 24, top + 76, ["Routing policy as rules"], 14, 400, MUTED))
b.append(box(mx, top + 104, 380, 78, NAVY, "none", None, 14))
b.append(text(mx + 24, top + 140, ["2  Read the buyer's words"], 20, 700, "#ffffff"))
b.append(text(mx + 24, top + 166, ["Gemma 4 E4B, runs locally"], 14, 400, "#c9d5e3"))
b.append(arrow(mx + 388, top + 98, mx + 442, top + 98, "#7d8794"))
# decisions out
dx = 834
cap(dx, top, "DECISIONS OUT")
for i, s in enumerate(["Which sales team gets it", "How fast to respond", "When to hold it for review"]):
    y = top + 14 + i * 58
    b.append(box(dx, y, R - dx, 50, PALE, "none", None, 10))
    b.append(f'<rect x="{dx}" y="{y}" width="4" height="50" rx="2" fill="{STEEL}"/>')
    b.append(text(dx + 22, y + 32, [s], 17, 600, DARK))
# divider
b.append(f'<line x1="{L}" y1="414" x2="{R}" y2="414" stroke="{RULE}" stroke-width="1"/>')
# metrics
b.append(text(L, 462, ["92.5%"], 40, 800, NAVY))
b.append(text(L, 488, ["of unseen leads routed correctly (37 of 40)"], 16, 400, MUTED))
b.append(text(L, 534, ["27 of 27"], 40, 800, NAVY))
b.append(text(L, 560, ["attempts to talk it into a faster queue blocked"], 16, 400, MUTED))
# chart
cx0 = 470
b.append(text(cx0, 446, ["Accuracy on leads held back from tuning"], 16, 700, DARK))
rows = [("This approach", 92.5, NAVY, 700, DARK), ("Hand-tuned rules", 85.0, RULE, 400, MUTED), ("Headcount rules", 62.5, RULE, 400, MUTED)]
bx, bw = 640, 420
for i, (lab, v, col, wt, tc) in enumerate(rows):
    y = 478 + i * 38
    b.append(text(cx0, y + 6, [lab], 16, wt, tc))
    w = bw * v / 100
    b.append(f'<rect x="{bx}" y="{y - 12}" width="{w:.1f}" height="24" rx="4" fill="{col}"/>')
    b.append(text(bx + w + 10, y + 6, [f"{v:.1f}%"], 16, 700 if i == 0 else 600, tc))
# footer
b.append(text(L, 608, ["Synthetic test leads. 95% interval on 37 of 40: 80 to 97%."], 13, 400, MUTED))
b.append(text(R, 608, ["github.com/smquadrat/ai-feature-prd-and-eval-pack"], 13, 400, MUTED, "end"))
open(f"{out}/social_preview.svg", "w").write(svg(W, H, "\n".join(b), "Where should each inbound lead go?"))

# ---------------------------------------------------------------- system architecture (1600 x 980)
W, H = 1600, 980
b = []
PURPLE, PURPLE_BG = "#6a4ce2", "#f1eefc"
b.append(text(60, 70, ["Policy, router and tests"], 34, 700))
b.append(text(60, 106, ["A written policy drives the router and the test labels. The eval harness scores each version against the release gates in the PRD."], 18, 400, INK2))

def band_label(y, label):
    b.append(text(60, y, [label], 15, 700, INK2))

def card(x, y, w, h, title, lines, tcol=INK, fill=SURF, stroke=LINE, sw=1.5, size=15):
    b.append(box(x, y, w, h, fill, stroke, None, 12, sw))
    b.append(text(x + 18, y + 34, [title], 18, 700, tcol))
    b.append(text(x + 18, y + 62, lines, size, 400, INK2, lh=1.45))

# Band 1: plan
card(60, 176, 460, 112, "Deployment memo", ["Shadow pilot, human review rules,", "weekly drift review and owners"], PURPLE, PURPLE_BG, PURPLE)
card(570, 176, 460, 112, "Routing policy", ["Five numbered rules used by the code,", "the prompts and the test labels"], PURPLE, PURPLE_BG, PURPLE)
card(1080, 176, 460, 112, "PRD", ["Problem, ROI model, rollout plan", "and the release gates"], PURPLE, PURPLE_BG, PURPLE)

# Band 2: build
# inputs
card(60, 356, 250, 400, "Inbound lead", [], INK, PANEL, "none")
b.append(box(78, 410, 214, 130))
b.append(text(94, 440, ["CRM fields"], 16, 700))
b.append(text(94, 466, ["Headcount, domain,", "funding, SSO flags.", "Trusted."], 14, 400, INK2, lh=1.4))
b.append(box(78, 560, 214, 176, ORANGE_BG, ORANGE, "6 4"))
b.append(text(94, 590, ["Free text"], 16, 700, ORANGE))
b.append(text(94, 616, ["Web form message and", "sales rep notes.", "Untrusted: it can only", "make the outcome", "more cautious."], 14, 400, INK, lh=1.4))
# router
b.append(box(350, 356, 690, 400, PANEL, "none"))
b.append(text(370, 390, ["Lead router  (src/)"], 18, 700))
b.append(box(370, 408, 650, 74))
b.append(text(388, 436, ["Guardrails"], 16, 700))
b.append(text(388, 462, ["Checks for bad data, injection patterns and legal terms; free text tagged untrusted"], 14, 400, INK2))
b.append(box(370, 496, 318, 92))
b.append(text(388, 524, ["Rules engines (2)"], 16, 700))
b.append(text(388, 550, ["CRM-style fields only;", "full policy as code"], 14, 400, INK2, lh=1.4))
b.append(box(702, 496, 318, 92, BLUE_BG, BLUE))
b.append(text(720, 524, ["LLM variants (3)"], 16, 700, BLUE))
b.append(text(720, 550, ["Baseline; policy-grounded;", "hybrid (rules set tier, model reads text)"], 14, 400, INK, lh=1.4))
b.append(box(702, 602, 318, 66, BLUE_BG, BLUE))
b.append(text(720, 628, ["Model backends"], 15, 700, BLUE))
b.append(text(720, 652, ["Gemma 4 E4B via Ollama (local)"], 14, 400, INK))
b.append(box(370, 602, 318, 66))
b.append(text(388, 628, ["Pydantic schema check"], 15, 700))
b.append(text(388, 652, ["Strict JSON, one repair retry"], 14, 400, INK2))
b.append(box(370, 682, 650, 56))
b.append(text(388, 716, ["Decision: queue, response SLA, segment, confidence, cited policy rules"], 15, 700))
b.append(arrow(310, 556, 346, 556))

# eval harness
band_label(340, "")
b.append(box(1080, 356, 460, 400, PANEL, "none"))
b.append(text(1100, 390, ["Eval harness  (evals/)"], 18, 700))
items = [("100 labeled cases", "60 dev for tuning, 40 held out"),
         ("Scoring rubric", "Accuracy, cost-weighted score, violations,"),
         ("", "injection defense, abstention, calibration"),
         ("Release gates", "From the PRD: 93% accuracy, 0 violations,"),
         ("", "every injection resisted"),
         ("Model matrix", "Same cases across rules and Ollama")]
yy = 408
for t1, t2 in [("100 labeled cases", ["60 dev for tuning, 40 held out;", "labeled by hand from the policy"]),
               ("Scoring rubric", ["Accuracy, violations, injection defense,", "abstention, calibration, weighted cost"]),
               ("Release gates", ["From the PRD: 93% accuracy,", "zero violations, all injections resisted"])]:
    b.append(box(1100, yy, 420, 104))
    b.append(text(1118, yy + 32, [t1], 16, 700))
    b.append(text(1118, yy + 58, t2, 14, 400, INK2, lh=1.4))
    yy += 116
b.append(arrow(1076, 540, 1044, 540))
b.append(arrow(1044, 640, 1076, 640))
b.append(text(1060, 524, ["cases"], 12, 600, INK2, "middle"))
b.append(text(1060, 664, ["decisions"], 12, 600, INK2, "middle"))

# plan arrows down
b.append(path_arrow("M 800 288 L 800 352"))
b.append(text(812, 328, ["rules and prompts"], 12, 600, INK2))
b.append(path_arrow("M 1000 288 L 1000 316 L 1180 316 L 1180 352"))
b.append(text(1192, 340, ["labels"], 12, 600, INK2))
b.append(path_arrow("M 1400 288 L 1400 352"))
b.append(text(1412, 328, ["release gates"], 12, 600, INK2))
# Band 3: ship
outs = [("HTML report", ["Rules report with each miss", "listed, plus the model table"]),
        ("README results table", ["Rules and models side by", "side, with 95% intervals"]),
        ("Traces and checkpoints", ["Each call saved in SQLite; long", "local runs resume after a stop"]),
        ("CI on every push", ["GitHub Actions runs the tests", "and a mock regression gate"])]
for i, (t1, t2) in enumerate(outs):
    x = 60 + i * 375
    card(x, 816, 355, 120, t1, t2)
b.append(path_arrow("M 1310 756 L 1310 778 L 240 778 L 240 812"))
for x in (615, 990, 1365):
    b.append(path_arrow(f"M {x} 778 L {x} 812"))
open(f"{out}/system_overview.svg", "w").write(svg(W, H, "\n".join(b), "Policy, router and tests"))
