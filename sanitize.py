import re
import sys
from pathlib import Path
import fitz
from collections import defaultdict


# ---------------------------------------------------------
# PDF text extraction
# ---------------------------------------------------------
def extract_text_from_pdf(pdf_path: Path) -> str:
    text_chunks = []
    with fitz.open(pdf_path) as doc:
        for page in doc:
            extracted = page.get_text() or ""
            text_chunks.append(extracted)
    return "\n".join(text_chunks)


# ---------------------------------------------------------
# Parse raw transactions
# ---------------------------------------------------------
def sanitize_statement(input_text: str):
    date_pattern = r"\b(\d{1,2})\s([A-Za-z]{3}),\s(\d{4})\b"
    time_pattern = r"\b(\d{1,2}:\d{2}\s(?:AM|PM))\b"
    party_pattern = r"(Paid to|Received from) (.+)"
    topup_pattern = r"(Top-up to) (.+)"
    amount_pattern = r"₹([\d\.]+)"

    lines = input_text.splitlines()
    transactions = []
    n = len(lines)

    i = 0
    while i < n:
        line = lines[i]
        date_match = re.search(date_pattern, line)

        if date_match:
            day, mon, year = date_match.groups()
            date_full = f"{day} {mon}, {year}"
            date_display = f"{day}-{mon}"

            time_match = re.search(time_pattern, lines[i+1]) if i+1 < n else None
            time = time_match.group(1) if time_match else None

            kind = None
            entity = None
            reason = ""

            line2 = lines[i+2] if i+2 < n else ""

            # Paid / Received
            party_match = re.search(party_pattern, line2)
            topup_match = re.search(topup_pattern, line2)

            if party_match:
                mode, entity = party_match.groups()
                entity = entity.strip()
                if mode == "Paid to":
                    kind = "paid"
                else:
                    kind = "received"
            elif topup_match:
                _, entity = topup_match.groups()
                entity = entity.strip()
                kind = "topup"
                reason = "Top-up (ignored)"

            amount = None
            for j in range(i, min(i+10, n)):
                amt = re.search(amount_pattern, lines[j])
                if amt:
                    amount = float(amt.group(1))
                    break

            if amount is not None:
                transactions.append({
                    "date_full": date_full,
                    "date_display": date_display,
                    "time": time,
                    "kind": kind,
                    "entity": entity,
                    "amount": amount,
                    "reason": reason
                })

        i += 1

    return transactions


# ---------------------------------------------------------
# Apply group-adjustment logic
# ---------------------------------------------------------
def apply_group_adjustment(tx):
    by_date = defaultdict(list)
    for t in tx:
        by_date[t["date_display"]].append(t)

    for date, items in by_date.items():
        reimburse = sum(
            t["amount"] for t in items
            if t["kind"] == "received" and t["amount"] > 50
        )

        if reimburse == 0:
            continue

        paid_items = [t for t in items if t["kind"] == "paid"]
        if not paid_items:
            continue

        largest = max(paid_items, key=lambda t: t["amount"])

        original = largest["amount"]
        adjusted = original - reimburse
        largest["amount"] = adjusted
        if adjusted < 0:
            largest["reason"] = "group-adjusted (neg)"
        else:
            largest["reason"] = "group-adjusted"

    return tx


# ---------------------------------------------------------
# Build markdown output
# ---------------------------------------------------------
def build_markdown(tx):
    md = []

    # ------------------ TABLE ------------------
    tx_sorted = sorted(tx, key=lambda x: x["amount"], reverse=True)

    md.append("# Sanitized Transactions\n")
    md.append("| date | entity | ₹ | reason |")
    md.append("| --- | --- | --- | --- |")

    for t in tx_sorted:
        # Obsidian date linking: [[07-Dec]]
        d = t["date_display"]
        day, mon = d.split("-")
        day = day.zfill(2)
        date_link = f"[[{day}-{mon}]]"

        entity = t["entity"] or ""
        amt = f"{t['amount']:.2f}".rstrip("0").rstrip(".")
        reason = t["reason"]
        md.append(f"| {date_link} | {entity} | {amt} | {reason} |")

    # ------------------ ENTITY REPEATS ------------------
    md.append("\n## Repeated entities (with net total)\n")

    per_entity = defaultdict(lambda: {"terms": [], "net": 0})

    for t in tx:
        if t["kind"] not in ("paid", "received"):
            continue
        if t["entity"] == "Shailendra Xalxo":
            continue

        ent = t["entity"]
        amt = t["amount"]

        if t["kind"] == "paid":
            sign, signed = "+", amt
        else:
            sign, signed = "-", -amt

        per_entity[ent]["terms"].append((sign, amt))
        per_entity[ent]["net"] += signed

    repeated = {e: d for e, d in per_entity.items() if len(d["terms"]) > 1}

    # Sort by net descending
    repeated_sorted = sorted(
        repeated.items(),
        key=lambda kv: kv[1]["net"],
        reverse=True
    )

    if not repeated_sorted:
        md.append("_No repeated entities found._")
    else:
        for ent, data in repeated_sorted:
            expr = ""
            for idx, (sign, amt) in enumerate(data["terms"]):
                val = f"{amt:.2f}".rstrip("0").rstrip(".")
                if idx == 0:
                    expr += val if sign == "+" else f"-{val}"
                else:
                    expr += f" {sign} {val}"

            net = data["net"]
            net_str = f"{net:.2f}".rstrip("0").rstrip(".")
            if net > 0:
                net_str = f"+{net_str}"

            md.append(f"- **{ent}** — {expr} = {net_str}")

    # ------------------ IMPULSIVE SPENDS (<40) ------------------
    imp_total = 0
    for t in tx:
        if t["kind"] != "paid":
            continue
        if t["entity"] == "Shailendra Xalxo":
            continue
        if t["amount"] < 40:
            imp_total += t["amount"]

    imp_str = f"{imp_total:.2f}".rstrip("0").rstrip(".")

    md.append("\n## Impulsive spends (<40)\n")
    md.append(f"Total: {imp_str}")

    # ------------------ NET TOTAL ------------------
    net = 0
    for t in tx:
        if t["entity"] == "Shailendra Xalxo":
            continue
        if t["kind"] == "paid":
            net += t["amount"]
        elif t["kind"] == "received":
            net -= t["amount"]

    net_str = f"{net:.2f}".rstrip("0").rstrip(".")
    if net > 0:
        net_str = f"+{net_str}"

    md.append("\n## Net total\n")
    md.append(net_str)

    # ------------------ RAW DEBUG ------------------
    md.append("\n## Raw transactions (debug)\n")
    for t in tx:
        if t["entity"] == "Shailendra Xalxo":
            continue
        amt = f"{t['amount']:.2f}".rstrip("0").rstrip(".")
        md.append(f"- {t['date_full']} {t['time']} — {t['kind']} — {t['entity']} — ₹{amt}")

    return "\n".join(md)


# ---------------------------------------------------------
# MONTH extraction for filename
# ---------------------------------------------------------
def extract_months(tx):
    months = sorted({t["date_display"].split("-")[1] for t in tx})
    return "-".join(months) + "-Spending.md"


# ---------------------------------------------------------
# Main
# ---------------------------------------------------------
if __name__ == "__main__":
    pdfs = list(Path(".").glob("*.pdf"))
    if len(pdfs) == 0:
        print("No PDF found.")
        sys.exit(1)
    if len(pdfs) > 1:
        print("More than one PDF found.")
        sys.exit(1)

    pdf_path = pdfs[0]
    print("Processing:", pdf_path.name)

    raw = extract_text_from_pdf(pdf_path)
    print("Extracted chars:", len(raw))

    tx = sanitize_statement(raw)

    # remove Shailendra entirely
    tx = [t for t in tx if t["entity"] != "Shailendra Xalxo"]

    tx = apply_group_adjustment(tx)

    out_name = extract_months(tx)
    md = build_markdown(tx)

    with open(out_name, "w", encoding="utf-8") as f:
        f.write(md)

    print("Done. Created", out_name)
