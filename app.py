import re
import streamlit as st
import pandas as pd
import gspread
from google.oauth2.service_account import Credentials
from datetime import date
from PIL import Image
import pytesseract

st.set_page_config(page_title="Virat Logistics CashBook", page_icon="💰", layout="wide")

# --- SETTINGS ---
SHEET_NAME = "Virat_Logistics_Data"
TAB_NAME = "CashBook"
COLUMNS = ["Date", "Type", "Account", "Category", "Details", "Amount", "Party", "Vehicle", "LR_No"]

BANK_ACCOUNTS = [
    "Bank of Baroda",
    "Bank of Baroda Kim",
    "ICICI Bank",
    "IDFC First Bank"
]
LIQUID_ACCOUNTS = ["Cash"] + BANK_ACCOUNTS

RECEIVABLE_ACC = "Party Udhaar (Receivable)"
PAYABLE_ACC = "Dena Baki (Payable)"
ALL_ACCOUNTS = LIQUID_ACCOUNTS + [RECEIVABLE_ACC, PAYABLE_ACC]

# Sirf 3 apni gaadiyan hi Vehicle Profit mein aayengi
OWN_VEHICLES = [
    "GJ06ZZ0891",
    "GJ19Y8653",
    "GJ12BX4717"
]
VEHICLE_DROPDOWN_OPTIONS = OWN_VEHICLES + ["Market / Hired Truck", "Office / General"]

# Driver aur GPay naam se apni gaadi auto-detect karne ke liye
VEHICLE_KEYWORDS = {
    "GJ06ZZ0891": ["ishmail", "ismail", "aadil shah", "adil shah", "aadil", "adil"],
    "GJ19Y8653": ["alam khan", "shaybe alam", "shabe alam", "shaybe", "alam"],
    "GJ12BX4717": ["sher khan", "rukhsar bano", "rukhsar", "sher"]
}

CATEGORIES = [
    "Freight / Billing",
    "Hired Truck Bhada",
    "Diesel",
    "Toll / FASTag",
    "Driver Kharch",
    "Repair & Maintenance",
    "EMI / Insurance / Tax",
    "Office Expense",
    "Salary",
    "Opening Balance",
    "Other"
]

# --- GOOGLE SHEET CONNECTION ---
@st.cache_resource
def get_sheet():
    scopes = [
        "https://www.googleapis.com/auth/spreadsheets",
        "https://www.googleapis.com/auth/drive"
    ]
    creds = Credentials.from_service_account_info(
        st.secrets["gcp_service_account"], scopes=scopes
    )
    client = gspread.authorize(creds)
    spreadsheet = client.open(SHEET_NAME)
    try:
        ws = spreadsheet.worksheet(TAB_NAME)
    except gspread.exceptions.WorksheetNotFound:
        ws = spreadsheet.add_worksheet(title=TAB_NAME, rows="1000", cols="12")
        ws.append_row(COLUMNS, value_input_option="USER_ENTERED")
        return ws

    headers = ws.row_values(1)
    if not headers:
        ws.append_row(COLUMNS, value_input_option="USER_ENTERED")
    elif len(headers) < len(COLUMNS):
        for idx in range(len(headers), len(COLUMNS)):
            ws.update_cell(1, idx + 1, COLUMNS[idx])
    return ws

@st.cache_data(ttl=15)
def load_data():
    sheet = get_sheet()
    values = sheet.get_all_values()
    if not values or len(values) < 2:
        return pd.DataFrame(columns=COLUMNS)

    raw_headers = [str(h).strip() for h in values[0]]
    rows = values[1:]
    num_cols = len(raw_headers)
    clean_rows = [
        (r + [""] * (num_cols - len(r)))[:num_cols]
        for r in rows
        if any(str(cell).strip() for cell in r)
    ]
    if not clean_rows:
        return pd.DataFrame(columns=COLUMNS)

    df = pd.DataFrame(clean_rows, columns=raw_headers)
    for col in COLUMNS:
        if col not in df.columns:
            df[col] = ""
    df = df[COLUMNS]
    for txt_col in ["Date", "Type", "Account", "Category", "Details", "Party", "Vehicle", "LR_No"]:
        df[txt_col] = (
            df[txt_col]
            .fillna("")
            .astype(str)
            .str.strip()
            .replace({"nan": "", "None": ""})
        )
    df["Amount"] = (
        df["Amount"]
        .astype(str)
        .str.replace(",", "", regex=False)
        .str.replace("₹", "", regex=False)
        .str.strip()
    )
    df["Amount"] = pd.to_numeric(df["Amount"], errors="coerce").fillna(0.0)
    return df

def add_rows(rows):
    try:
        sheet = get_sheet()
        # Blank rows skip karke exact next row par likhne ke liye
        sheet.append_rows(rows, value_input_option="USER_ENTERED", table_range="A1")
        st.cache_data.clear()
        return True, ""
    except Exception as e:
        return False, repr(e)

# --- HELPER: "6k" -> 6000, "6.5k" -> 6500, "7,500" -> 7500 ---
def parse_amount_str(amt_str, suffix=""):
    val = float(str(amt_str).replace(",", ""))
    if suffix and suffix.lower() == "k":
        val *= 1000.0
    return val

# --- WHATSAPP & GPAY SMART PARSER (WITH LR NO. + AUTO SPLIT) ---
def parse_whatsapp_line(text, known_parties):
    raw = " ".join(text.split()).strip()
    if not raw:
        return []
    low = raw.lower()

    # 1. Date extract
    parsed_date = date.today()
    date_match = re.search(r"\b(\d{1,2})[/-](\d{1,2})[/-](\d{2,4})\b", raw)
    iso_match = re.search(r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b", raw)
    if iso_match:
        try:
            y, m, d = map(int, iso_match.groups())
            parsed_date = date(y, m, d)
        except ValueError:
            pass
    elif date_match:
        try:
            d, m, y = map(int, date_match.groups())
            if y < 100:
                y += 2000
            parsed_date = date(y, m, d)
        except ValueError:
            pass

    # 2. LR No. extract
    lr_no = ""
    lr_match = re.search(
        r"\b(?:lr|l\.r\.?)\s*(?:no\.?|number|#|:|-)?\s*([A-Za-z0-9/\-]+)",
        raw,
        flags=re.IGNORECASE
    )
    if lr_match:
        lr_no = lr_match.group(1).strip().rstrip(".,")

    # 3. Vehicle extract (sirf 3 apni gaadiyan, baaki sab Market / Hired Truck)
    vehicle = "Office / General"
    driver_matched = False
    veh_match = re.search(r"\b([A-Z]{2}[-\s]?\d{2}[-\s]?[A-Z]{1,2}[-\s]?\d{4})\b", raw, flags=re.IGNORECASE)
    if veh_match:
        found_v = re.sub(r"[-\s]", "", veh_match.group(1)).upper()
        if found_v in OWN_VEHICLES:
            vehicle = found_v
        else:
            vehicle = "Market / Hired Truck"
    else:
        for v_no, kw_list in VEHICLE_KEYWORDS.items():
            if any(kw in low for kw in kw_list):
                vehicle = v_no
                driver_matched = True
                break
        if vehicle == "Office / General" and any(w in low for w in ["hired", "market", "bahar ki gaadi", "through"]):
            vehicle = "Market / Hired Truck"

    # 4. Special Trip + Broker Auto-Split (supports 6k, 6.5k, 6500, etc.)
    booking_match = re.search(
        r"\bbooking\s*(?:₹|rs\.?|inr)?\s*(\d[\d,]*(?:\.\d{1,2})?)\s*(k)?\b",
        raw,
        flags=re.IGNORECASE
    )
    frt_match = re.search(
        r"\b(?:frt|freight|hire|bhada)\s*(?:₹|rs\.?|inr)?\s*(\d[\d,]*(?:\.\d{1,2})?)\s*(k)?\b",
        raw,
        flags=re.IGNORECASE
    )
    broker_match = re.search(
        r"\bthrough\s+([A-Za-z0-9 &.\-]+?)(?=\s+(?:frt|freight|hire|bhada|booking|rs|₹|\d)|\.|,|$)",
        raw,
        flags=re.IGNORECASE
    )

    if booking_match and frt_match:
        booking_amt = parse_amount_str(booking_match.group(1), booking_match.group(2))
        frt_amt = parse_amount_str(frt_match.group(1), frt_match.group(2))
        broker_name = broker_match.group(1).strip() if broker_match else ""

        party_name = ""
        for p in sorted(known_parties, key=len, reverse=True):
            if p and p.lower() in low:
                party_name = p
                break

        if not party_name:
            bp_match = re.search(
                r"\bto\s+([A-Za-z0-9 &.\-]+?)\s*\(\s*billing\s*party\s*\)",
                raw,
                flags=re.IGNORECASE
            )
            if bp_match:
                party_name = bp_match.group(1).strip()
            else:
                bp_fallback = re.search(
                    r"([A-Za-z0-9 &.\-]+?)\s*\(\s*billing\s*party\s*\)",
                    raw,
                    flags=re.IGNORECASE
                )
                if bp_fallback:
                    party_name = bp_fallback.group(1).strip()

        return [
            {
                "Date": str(parsed_date),
                "Type": "Income",
                "Account": RECEIVABLE_ACC,
                "Category": "Freight / Billing",
                "Details": raw,
                "Amount": booking_amt,
                "Party": party_name,
                "Vehicle": vehicle,
                "LR_No": lr_no
            },
            {
                "Date": str(parsed_date),
                "Type": "Expense",
                "Account": PAYABLE_ACC,
                "Category": "Hired Truck Bhada",
                "Details": raw,
                "Amount": frt_amt,
                "Party": broker_name,
                "Vehicle": vehicle,
                "LR_No": lr_no
            }
        ]

    # 5. Normal single-entry parsing (GPay / UPI SS + WhatsApp text)
    party = ""
    for p in sorted(known_parties, key=len, reverse=True):
        if p and p.lower() in low:
            party = p
            break

    if not party:
        to_match = re.search(
            r"\bTo[:\s]+([A-Za-z][A-Za-z\s.]{1,35}?)(?=\s+(?:\+91|••••|\*{2,}|\.{2,}|from\b|on\b|google\b|upi\b|bank\b|completed\b|pay\b|₹|rs\b|\d)|$)",
            raw,
            flags=re.IGNORECASE
        )
        if to_match:
            candidate_party = to_match.group(1).strip(" .:-")
            if candidate_party.lower() not in ["you", "self", "bank", "virat logistics"]:
                party = candidate_party.title()

    cleaned_for_amt = raw
    cleaned_for_amt = re.sub(r"\b(?:upi\s*reference\s*number|utr|ref(?:erence)?\s*(?:no\.?|number|id)?|transaction\s*id|txn\s*id)\s*[:#\-]?\s*[A-Za-z0-9]+", " ", cleaned_for_amt, flags=re.IGNORECASE)
    cleaned_for_amt = re.sub(r"\b(?:lr|l\.r\.?)\s*(?:no\.?|number|#|:|-)?\s*[A-Za-z0-9/\-]+", " ", cleaned_for_amt, flags=re.IGNORECASE)
    cleaned_for_amt = re.sub(r"\b[A-Z]{2}\s?\d{2}\s?[A-Z]{1,2}\s?\d{4}\b", " ", cleaned_for_amt, flags=re.IGNORECASE)
    cleaned_for_amt = re.sub(r"\b\d{1,2}[/-]\d{1,2}[/-]\d{2,4}\b", " ", cleaned_for_amt)
    cleaned_for_amt = re.sub(r"\b\d{4}-\d{1,2}-\d{1,2}\b", " ", cleaned_for_amt)
    cleaned_for_amt = re.sub(r"\b\d{1,2}\s+(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\s+\d{2,4}\b", " ", cleaned_for_amt, flags=re.IGNORECASE)
    cleaned_for_amt = re.sub(r"\b\d{1,2}:\d{2}\s*(?:am|pm)?\b", " ", cleaned_for_amt, flags=re.IGNORECASE)
    cleaned_for_amt = re.sub(r"[•*\.xX]{2,}\s*\d+", " ", cleaned_for_amt)
    cleaned_for_amt = re.sub(r"\d+@\w+", " ", cleaned_for_amt)
    cleaned_for_amt = re.sub(r"\+91[\s\-]*\d*", " ", cleaned_for_amt)
    cleaned_for_amt = re.sub(r"\b(?:bank of baroda|bob|icici|idfc|sbi|hdfc|axis|kotak)\s*(?:bank)?\s*\d{3,4}\b", " ", cleaned_for_amt, flags=re.IGNORECASE)
    cleaned_for_amt = re.sub(r"\b\d{10,}\b", " ", cleaned_for_amt)

    amount = 0.0
    rs_match = re.search(
        r"(?:₹|rs\.?|inr)\s*(\d[\d,]*(?:\.\d{1,2})?)\s*(k)?\b",
        cleaned_for_amt,
        flags=re.IGNORECASE
    )
    if rs_match:
        amount = parse_amount_str(rs_match.group(1), rs_match.group(2))
    else:
        amt_candidates = re.findall(
            r"\b(\d[\d,]*(?:\.\d{1,2})?)\s*(k)?\b",
            cleaned_for_amt,
            flags=re.IGNORECASE
        )
        nums = []
        for num_str, suf in amt_candidates:
            try:
                val = parse_amount_str(num_str, suf)
                if val > 0 and val not in [2024, 2025, 2026, 2027]:
                    nums.append(val)
            except ValueError:
                pass
        if nums:
            comma_nums = [
                parse_amount_str(m.group(1), m.group(2))
                for m in re.finditer(r"\b(\d{1,3}(?:,\d{2,3})+(?:\.\d{1,2})?)\s*(k)?\b", cleaned_for_amt, flags=re.IGNORECASE)
            ]
            amount = comma_nums[0] if comma_nums else max(nums)

    account = "Cash"
    if "kim" in low:
        account = "Bank of Baroda Kim"
    elif "bob" in low or "baroda" in low:
        account = "Bank of Baroda"
    elif "icici" in low:
        account = "ICICI Bank"
    elif "idfc" in low:
        account = "IDFC First Bank"
    elif "udhaar" in low or "udhar" in low or "bill" in low or "baki" in low:
        account = RECEIVABLE_ACC
    elif "payable" in low or "dena" in low:
        account = PAYABLE_ACC
    elif any(w in low for w in ["gpay", "google pay", "upi", "neft", "rtgs", "imps", "bank", "online"]):
        account = BANK_ACCOUNTS[0]

    e_type = "Expense"
    category = "Other"
    if any(w in low for w in ["dena baki", "payable paid", "broker paid"]):
        e_type = "Payable Paid"
        category = "Payable Paid"
    elif any(w in low for w in ["udhaar received", "vasooli", "lena baki"]):
        e_type = "Udhaar Received"
        category = "Udhaar Received"
    elif any(w in low for w in ["diesel", "fuel", "petrol", "pump", "cng"]):
        category = "Diesel"
    elif any(w in low for w in ["toll", "fastag", "fasttag", "blackbuck"]):
        category = "Toll / FASTag"
    elif driver_matched or any(w in low for w in ["driver", "kharch", "bhatta", "advance", "khoraki", "hamali"]):
        category = "Driver Kharch"
    elif any(w in low for w in ["repair", "service", "tyre", "tire", "puncher", "puncture", "oil", "spare", "mechanic"]):
        category = "Repair & Maintenance"
    elif any(w in low for w in ["emi", "insurance", "tax", "permit", "passing", "fitness"]):
        category = "EMI / Insurance / Tax"
    elif any(w in low for w in ["salary", "pagar"]):
        category = "Salary"
    elif any(w in low for w in ["office", "rent", "light", "tea", "chai", "wifi", "recharge"]):
        category = "Office Expense"
    elif any(w in low for w in ["hired", "broker", "market truck"]):
        category = "Hired Truck Bhada"
    elif any(w in low for w in ["received", "recd", "aaya", "jama", "credit", "payment in", "bhada aaya"]):
        category = "Freight / Billing"
        e_type = "Income"
    elif any(w in low for w in ["freight", "billing", "trip"]):
        category = "Freight / Billing"
        e_type = "Income"

    return [{
        "Date": str(parsed_date),
        "Type": e_type,
        "Account": account,
        "Category": category,
        "Details": raw,
        "Amount": float(amount),
        "Party": party,
        "Vehicle": vehicle,
        "LR_No": lr_no
    }]

# --- BALANCE & REPORT CALCULATIONS ---
def add_month_cols(df):
    if df.empty:
        out = df.copy()
        out["ParsedDate"] = pd.NaT
        out["MonthKey"] = ""
        out["Month"] = ""
        return out
    out = df.copy()
    try:
        out["ParsedDate"] = pd.to_datetime(out["Date"], errors="coerce", format="mixed")
    except Exception:
        out["ParsedDate"] = pd.to_datetime(out["Date"], errors="coerce")
    out["MonthKey"] = out["ParsedDate"].dt.strftime("%Y-%m").fillna("")
    out["Month"] = out["ParsedDate"].dt.strftime("%b %Y").fillna("")
    return out

def calc_balance(df, account):
    if df.empty:
        return 0.0
    sub = df[df["Account"] == account]
    inflow = sub[sub["Type"].isin(["Opening Balance", "Income", "Transfer In"])]["Amount"].sum()
    outflow = sub[sub["Type"].isin(["Expense", "Transfer Out"])]["Amount"].sum()
    return float(inflow - outflow)

def calc_payable(df):
    if df.empty:
        return 0.0
    sub = df[df["Account"] == PAYABLE_ACC]
    added = sub[sub["Type"].isin(["Opening Balance", "Expense", "Transfer Out"])]["Amount"].sum()
    paid = sub[sub["Type"].isin(["Transfer In", "Income"])]["Amount"].sum()
    return float(added - paid)

def get_monthly_summary(df):
    empty_m = pd.DataFrame(columns=["MonthKey", "Month", "Income", "Expense", "Profit"])
    if df.empty:
        return empty_m, pd.DataFrame()
    ie_df = add_month_cols(df[df["Type"].isin(["Income", "Expense"])])
    ie_df = ie_df.dropna(subset=["ParsedDate"])
    if ie_df.empty:
        return empty_m, pd.DataFrame()

    monthly = ie_df.pivot_table(
        index=["MonthKey", "Month"],
        columns="Type",
        values="Amount",
        aggfunc="sum",
        fill_value=0.0
    ).reset_index()

    if "Income" not in monthly.columns:
        monthly["Income"] = 0.0
    if "Expense" not in monthly.columns:
        monthly["Expense"] = 0.0

    monthly["Profit"] = monthly["Income"] - monthly["Expense"]
    monthly = monthly.sort_values("MonthKey", ascending=False).reset_index(drop=True)
    return monthly, ie_df

def get_party_summary(df, account, mode="receivable"):
    cols = ["Party", "Opening", "Total Billed", "Received", "Lena Baki"] if mode == "receivable" else ["Party", "Opening", "Udhaar Kharch", "Paid", "Dena Baki"]
    if df.empty:
        return pd.DataFrame(columns=cols)
    sub = df[df["Account"] == account].copy()
    if sub.empty:
        return pd.DataFrame(columns=cols)

    sub["PartyLabel"] = sub["Party"].apply(lambda x: x if x else "Unassigned / Purani Entry")
    rows = []
    for party, grp in sub.groupby("PartyLabel"):
        if mode == "receivable":
            opening = grp[grp["Type"] == "Opening Balance"]["Amount"].sum()
            billed = grp[grp["Type"].isin(["Income", "Transfer In"])]["Amount"].sum()
            recd = grp[grp["Type"].isin(["Expense", "Transfer Out"])]["Amount"].sum()
            bal = opening + billed - recd
            rows.append({
                "Party": party,
                "Opening": float(opening),
                "Total Billed": float(billed),
                "Received": float(recd),
                "Lena Baki": float(bal)
            })
        else:
            opening = grp[grp["Type"] == "Opening Balance"]["Amount"].sum()
            exp = grp[grp["Type"].isin(["Expense", "Transfer Out"])]["Amount"].sum()
            paid = grp[grp["Type"].isin(["Transfer In", "Income"])]["Amount"].sum()
            bal = opening + exp - paid
            rows.append({
                "Party": party,
                "Opening": float(opening),
                "Udhaar Kharch": float(exp),
                "Paid": float(paid),
                "Dena Baki": float(bal)
            })

    res = pd.DataFrame(rows)
    sort_col = "Lena Baki" if mode == "receivable" else "Dena Baki"
    return res.sort_values(sort_col, ascending=False).reset_index(drop=True)

def get_vehicle_profit(ie_df, selected_month="All Months"):
    cols = ["Vehicle", "Income", "Expense", "Net Profit", "Margin %"]
    if ie_df.empty:
        return pd.DataFrame(columns=cols), pd.DataFrame()
    sub = ie_df.copy()
    if selected_month != "All Months":
        sub = sub[sub["Month"] == selected_month]
    if sub.empty:
        return pd.DataFrame(columns=cols), pd.DataFrame()

    sub = sub[sub["Vehicle"].isin(OWN_VEHICLES)].copy()
    if sub.empty:
        return pd.DataFrame(columns=cols), pd.DataFrame()

    sub["VehicleLabel"] = sub["Vehicle"]
    piv = sub.pivot_table(
        index="VehicleLabel",
        columns="Type",
        values="Amount",
        aggfunc="sum",
        fill_value=0.0
    ).reset_index().rename(columns={"VehicleLabel": "Vehicle"})

    if "Income" not in piv.columns:
        piv["Income"] = 0.0
    if "Expense" not in piv.columns:
        piv["Expense"] = 0.0

    piv["Net Profit"] = piv["Income"] - piv["Expense"]
    piv["Margin %"] = piv.apply(
        lambda r: (r["Net Profit"] / r["Income"] * 100.0) if r["Income"] > 0 else 0.0,
        axis=1
    )
    piv = piv[cols].sort_values("Net Profit", ascending=False).reset_index(drop=True)
    return piv, sub

# --- HEADER & REFRESH ---
h1, h2 = st.columns([5, 1])
with h1:
    st.title("💰 Virat Logistics — Cash & Bank Book")
with h2:
    if st.button("🔄 Refresh", use_container_width=True):
        st.cache_data.clear()
        st.rerun()

df = load_data()
df_m = add_month_cols(df)
monthly_df, ie_df = get_monthly_summary(df)

existing_parties = sorted([p for p in df["Party"].unique().tolist() if p]) if not df.empty else []
existing_lrs = sorted([lr for lr in df["LR_No"].unique().tolist() if lr]) if not df.empty else []
available_months = monthly_df["Month"].tolist() if not monthly_df.empty else []

# --- LIVE BALANCES (HAMESHA OVERALL LIVE) ---
cash_bal = calc_balance(df, "Cash")
bank_balances = {bank: calc_balance(df, bank) for bank in BANK_ACCOUNTS}
total_bank_bal = sum(bank_balances.values())
total_liquid = cash_bal + total_bank_bal

receivable_bal = calc_balance(df, RECEIVABLE_ACC)
payable_bal = calc_payable(df)
net_position = total_liquid + receivable_bal - payable_bal

c1, c2, c3 = st.columns(3)
c1.metric("💵 Cash Balance", f"₹ {cash_bal:,.2f}")
c2.metric("🏦 Total Bank Balance", f"₹ {total_bank_bal:,.2f}")
c3.metric("💼 Total Cash + Bank", f"₹ {total_liquid:,.2f}")

if BANK_ACCOUNTS:
    st.caption("🏦 Bank-wise Live Balance")
    b_cols = st.columns(len(BANK_ACCOUNTS))
    for i, bank in enumerate(BANK_ACCOUNTS):
        b_cols[i].metric(bank, f"₹ {bank_balances[bank]:,.2f}")

st.caption("📋 Market Udhaari & Net Position (Accrual)")
u1, u2, u3 = st.columns(3)
u1.metric("📥 Lena Baki (Party Udhaar)", f"₹ {receivable_bal:,.2f}")
u2.metric("📤 Dena Baki (Payable)", f"₹ {payable_bal:,.2f}")
u3.metric("⚖️ Net Position", f"₹ {net_position:,.2f}", help="Cash + Bank + Lena Baki - Dena Baki")

# --- DASHBOARD MONTH SELECTOR (PURANE MAHINE KA DATA DEKHNE KE LIYE) ---
st.caption("📊 Accrual Profit & Loss (Month Select Karein)")
dash_m_col1, dash_m_col2 = st.columns([2, 3])
with dash_m_col1:
    curr_month_label = date.today().strftime("%b %Y")
    dash_month_options = ["All Months"] + available_months
    default_idx = dash_month_options.index(curr_month_label) if curr_month_label in dash_month_options else 0
    selected_dash_month = st.selectbox("Dashboard Month Chunein", dash_month_options, index=default_idx)

total_inc = df[df["Type"] == "Income"]["Amount"].sum() if not df.empty else 0.0
total_exp = df[df["Type"] == "Expense"]["Amount"].sum() if not df.empty else 0.0

if selected_dash_month == "All Months":
    sel_inc, sel_exp = total_inc, total_exp
    sel_label = "Overall"
else:
    sel_row = monthly_df[monthly_df["Month"] == selected_dash_month]
    sel_inc = float(sel_row["Income"].iloc[0]) if not sel_row.empty else 0.0
    sel_exp = float(sel_row["Expense"].iloc[0]) if not sel_row.empty else 0.0
    sel_label = selected_dash_month

p1, p2, p3, p4 = st.columns(4)
p1.metric(f"📈 {sel_label} Income", f"₹ {sel_inc:,.2f}")
p2.metric(f"📉 {sel_label} Expense", f"₹ {sel_exp:,.2f}")
p3.metric(f"🗓️ {sel_label} Profit", f"₹ {(sel_inc - sel_exp):,.2f}")
p4.metric("📊 All-Time Profit", f"₹ {(total_inc - total_exp):,.2f}")

st.divider()

# --- 7 TABS ---
tab1, tab_wa, tab2, tab3, tab4, tab5, tab6 = st.tabs([
    "➕ Entry",
    "⚡ WhatsApp Paste",
    "🔄 Vasooli / Transfer",
    "👥 Party Outstanding",
    "🚛 Vehicle Profit",
    "📊 Monthly Profit",
    "📒 Passbook"
])

# ==========================================
# TAB 1: INCOME / EXPENSE / PAYABLE PAID / UDHAAR RECEIVED / OPENING BALANCE
# ==========================================
with tab1:
    st.caption("💡 Credit/Billing trip ke liye **Income** > **Party Udhaar (Receivable)**, aur udhaar kharch ke liye **Expense** > **Dena Baki (Payable)** chunein. Payment adjust karne ke liye **Payable Paid** ya **Udhaar Received** chunein (Profit par zero asar).")
    with st.form("entry_form", clear_on_submit=True):
        col1, col2, col3 = st.columns(3)
        with col1:
            e_date = st.date_input("Date", date.today())
            e_type = st.selectbox(
                "Entry Type",
                ["Income", "Expense", "Payable Paid", "Udhaar Received", "Opening Balance"]
            )
            e_acc = st.selectbox("Account (Bank / Cash / Udhaar)", ALL_ACCOUNTS)
        with col2:
            e_cat = st.selectbox("Category", CATEGORIES)
            party_options = ["None / General", "+ New Party"] + existing_parties
            sel_party = st.selectbox("Select Party (Udhaar / Payment ke liye zaroori)", party_options)
            new_party = st.text_input("Nayi Party ka Naam (agar '+ New Party' chuna ho)")
        with col3:
            e_amt = st.number_input("Amount (₹)", min_value=0.0, step=100.0)
            sel_veh = st.selectbox("Vehicle (Gaadi No.)", VEHICLE_DROPDOWN_OPTIONS)

        c_lr, c_det = st.columns([1, 2])
        with c_lr:
            e_lr = st.text_input("LR No. (Optional)", placeholder="e.g., 5739")
        with c_det:
            e_det = st.text_input("Details / Route / UTR / Remarks")

        if st.form_submit_button("💾 Save Entry", use_container_width=True):
            final_party = new_party.strip() if sel_party == "+ New Party" else ("" if sel_party == "None / General" else sel_party)

            if e_amt <= 0:
                st.error("Amount 0 se zyada hona chahiye.")
            elif e_type in ["Payable Paid", "Udhaar Received"] and e_acc not in LIQUID_ACCOUNTS:
                st.error(f"{e_type} ke liye Account mein Cash ya apna Bank Account chunein.")
            elif (e_acc in [RECEIVABLE_ACC, PAYABLE_ACC] or e_type in ["Payable Paid", "Udhaar Received"]) and not final_party:
                st.error("Udhaar / Payment entry ke liye Party ka naam select ya type karna zaroori hai.")
            else:
                det_txt = e_det.strip() or f"{e_type} - {final_party}"
                if e_type == "Payable Paid":
                    rows_to_add = [
                        [str(e_date), "Transfer Out", e_acc, "Payable Paid", det_txt, float(e_amt), final_party, sel_veh, e_lr.strip()],
                        [str(e_date), "Transfer In", PAYABLE_ACC, "Payable Paid", det_txt, float(e_amt), final_party, sel_veh, e_lr.strip()]
                    ]
                elif e_type == "Udhaar Received":
                    rows_to_add = [
                        [str(e_date), "Transfer Out", RECEIVABLE_ACC, "Udhaar Received", det_txt, float(e_amt), final_party, sel_veh, e_lr.strip()],
                        [str(e_date), "Transfer In", e_acc, "Udhaar Received", det_txt, float(e_amt), final_party, sel_veh, e_lr.strip()]
                    ]
                else:
                    rows_to_add = [[
                        str(e_date), e_type, e_acc, e_cat,
                        det_txt, float(e_amt), final_party, sel_veh, e_lr.strip()
                    ]]

                ok, err = add_rows(rows_to_add)
                if ok:
                    st.success(f"✅ Save ho gaya! {e_type} ({final_party or e_acc}) - ₹ {e_amt:,.2f}")
                    st.session_state["last_save_msg"] = f"Last saved: {e_type} - ₹ {e_amt:,.2f} ({final_party or e_acc})"
                    st.rerun()
                else:
                    st.error(f"❌ Google Sheet mein save nahi hua! Error: {err}")

    if "last_save_msg" in st.session_state:
        st.info(st.session_state["last_save_msg"])
# ==========================================
# TAB 2: WHATSAPP QUICK PASTE + IMAGE UPLOAD
# ==========================================
with tab_wa:
    st.subheader("⚡ WhatsApp Paste & GPay Screenshot Upload")
    st.caption("1 multi-line message seedha paste karein. Agar 2–3 alag trips ek saath paste karni hon toh unke beech `---` lagayein.")

    input_mode = st.radio(
        "Entry Source Chunein:",
        ["📸 Upload Image (GPay SS / Bill)", "📝 Paste Text Message"],
        horizontal=True
    )

    if "Upload Image" in input_mode:
        uploaded_files = st.file_uploader(
            "GPay Screenshot ya Bill Photo upload karein (ek saath multiple bhi chalenge)",
            type=["png", "jpg", "jpeg", "webp"],
            accept_multiple_files=True
        )
        if uploaded_files and st.button("🔍 Read Screenshots (Extract Entries)", use_container_width=True):
            parsed_rows = []
            for uf in uploaded_files:
                try:
                    img = Image.open(uf)
                    extracted_text = pytesseract.image_to_string(img)
                    clean_text = " ".join([ln.strip() for ln in extracted_text.splitlines() if ln.strip()])
                    if clean_text:
                        res_list = parse_whatsapp_line(clean_text, existing_parties)
                        for r in res_list:
                            r["Details"] = f"[{uf.name}] {r['Details'][:120]}"
                            parsed_rows.append(r)
                    else:
                        st.warning(f"{uf.name} mein koi saaf text nahi mila.")
                except Exception as e:
                    st.error(f"{uf.name} read karne mein error: {e}")

            if parsed_rows:
                st.session_state["wa_preview"] = pd.DataFrame(parsed_rows)
                st.success(f"{len(parsed_rows)} entry row(s) extract ho gayi! Neeche Vehicle / Type / Party / LR_No check karke Save karein.")

    else:
        wa_text = st.text_area(
            "WhatsApp Messages Yahan Paste Karein",
            height=150,
            placeholder="DD 01H 9943\n8353905338.\nLr no. 5739.\nAnup Indus. Gundlav to Hle Maroli(billing party).\nThrough Veer FRT 6k booking 7500.\n---\nDiesel 2500 GJ12BX4717 ICICI"
        )
        if st.button("🔍 Parse Messages (Preview Banayein)", use_container_width=True):
            if not wa_text.strip():
                st.warning("Pehle kam se kam 1 message paste karein.")
            else:
                if "---" in wa_text:
                    blocks = [b.strip() for b in wa_text.split("---") if b.strip()]
                else:
                    joined_block = " ".join([ln.strip() for ln in wa_text.splitlines() if ln.strip()])
                    blocks = [joined_block]

                parsed_rows = []
                for blk in blocks:
                    res_list = parse_whatsapp_line(blk, existing_parties)
                    parsed_rows.extend(res_list)
                st.session_state["wa_preview"] = pd.DataFrame(parsed_rows)

    if "wa_preview" in st.session_state and not st.session_state["wa_preview"].empty:
        st.info("💡 **Vehicle** dropdown mein aapki 3 gaadiyan aur `Market / Hired Truck` hai. **Dena Baki payment** ke liye Type mein **`Payable Paid`** aur **Party se payment aaye** toh **`Udhaar Received`** chunein.")
        edited_df = st.data_editor(
            st.session_state["wa_preview"],
            num_rows="dynamic",
            use_container_width=True,
            column_config={
                "Type": st.column_config.SelectboxColumn(
                    "Type",
                    options=["Income", "Expense", "Opening Balance", "Payable Paid", "Udhaar Received"]
                ),
                "Account": st.column_config.SelectboxColumn("Account", options=ALL_ACCOUNTS),
                "Category": st.column_config.SelectboxColumn("Category", options=CATEGORIES),
                "Vehicle": st.column_config.SelectboxColumn("Vehicle", options=VEHICLE_DROPDOWN_OPTIONS),
                "Amount": st.column_config.NumberColumn("Amount (₹)", min_value=0.0, step=100.0),
                "LR_No": st.column_config.TextColumn("LR No.")
            }
        )

        col_s1, col_s2 = st.columns([3, 1])
        with col_s1:
            if st.button("✅ Save All Entries to Sheet", type="primary", use_container_width=True):
                to_save = []
                for _, r in edited_df.iterrows():
                    amt = float(pd.to_numeric(r["Amount"], errors="coerce") or 0.0)
                    if amt <= 0:
                        continue
                    r_date = str(r["Date"]).strip()
                    r_type = str(r["Type"]).strip()
                    r_acc = str(r["Account"]).strip()
                    r_cat = str(r["Category"]).strip()
                    r_det = str(r["Details"]).strip()
                    r_party = str(r["Party"]).strip()
                    r_veh = str(r["Vehicle"]).strip()
                    r_lr = str(r.get("LR_No", "")).strip()

                    if r_type == "Payable Paid":
                        to_save.append([r_date, "Transfer Out", r_acc, "Payable Paid", r_det, amt, r_party, r_veh, r_lr])
                        to_save.append([r_date, "Transfer In", PAYABLE_ACC, "Payable Paid", r_det, amt, r_party, r_veh, r_lr])
                    elif r_type == "Udhaar Received":
                        to_save.append([r_date, "Transfer Out", RECEIVABLE_ACC, "Udhaar Received", r_det, amt, r_party, r_veh, r_lr])
                        to_save.append([r_date, "Transfer In", r_acc, "Udhaar Received", r_det, amt, r_party, r_veh, r_lr])
                    else:
                        to_save.append([r_date, r_type, r_acc, r_cat, r_det, amt, r_party, r_veh, r_lr])

                if to_save:
                    ok, err = add_rows(to_save)
                    if ok:
                        st.session_state.pop("wa_preview", None)
                        st.success(f"{len(to_save)} row(s) Google Sheet mein save ho gayi!")
                        st.rerun()
                    else:
                        st.error(f"Google Sheet mein save nahi hua: {err}")
                else:
                    st.error("Kisi bhi row mein Amount 0 se zyada nahi hai.")
        with col_s2:
            if st.button("🗑️ Clear", use_container_width=True):
                st.session_state.pop("wa_preview", None)
                st.rerun()

# ==========================================
# TAB 3: VASOOLI / PAYABLE / CONTRA TRANSFER
# ==========================================
with tab2:
    mode = st.radio(
        "Kya record karna hai?",
        [
            "📥 Party se Payment Aaya (Udhaar Vasooli)",
            "📤 Udhaar Chukaaya (Payable Payment)",
            "🔄 Cash / Bank Transfer (Contra)"
        ],
        horizontal=True
    )

    if "Udhaar Vasooli" in mode:
        rec_df_quick = get_party_summary(df, RECEIVABLE_ACC, "receivable")
        due_parties = rec_df_quick[rec_df_quick["Lena Baki"] > 0]["Party"].tolist() if not rec_df_quick.empty else []
        vasooli_parties = list(dict.fromkeys(due_parties + existing_parties))

        with st.form("vasooli_form", clear_on_submit=True):
            t1, t2, t3 = st.columns(3)
            with t1:
                t_date = st.date_input("Payment Date", date.today())
                to_acc = st.selectbox("Kis Account Mein Paisa Aaya?", LIQUID_ACCOUNTS)
            with t2:
                sel_p = st.selectbox("Kis Party se Paisa Aaya?", ["+ New Party"] + vasooli_parties)
                new_p = st.text_input("Nayi Party ka Naam (agar list mein nahi hai)")
            with t3:
                t_amt = st.number_input("Received Amount (₹)", min_value=0.0, step=500.0)
                sel_lr = st.selectbox("LR No. Ref (Optional)", ["None", "+ Type LR"] + existing_lrs)
                custom_lr = st.text_input("Naya LR No. (agar '+ Type LR' chuna ho)")

            t_det = st.text_input("Bill Ref / Cheque / UTR No.")

            if st.form_submit_button("✅ Payment Receive Save Karein", use_container_width=True):
                final_p = new_p.strip() if sel_p == "+ New Party" else sel_p
                final_lr = custom_lr.strip() if sel_lr == "+ Type LR" else ("" if sel_lr == "None" else sel_lr)
                if t_amt <= 0:
                    st.error("Amount 0 se zyada hona chahiye.")
                elif not final_p:
                    st.error("Party ka naam select ya type karein.")
                else:
                    note = t_det.strip() or f"Udhaar received in {to_acc}"
                    ok, err = add_rows([
                        [str(t_date), "Transfer Out", RECEIVABLE_ACC, "Udhaar Received", note, float(t_amt), final_p, "", final_lr],
                        [str(t_date), "Transfer In", to_acc, "Udhaar Received", note, float(t_amt), final_p, "", final_lr]
                    ])
                    if ok:
                        st.success(f"₹ {t_amt:,.2f} ({final_p}) {to_acc} mein add aur Udhaar se kam ho gaya!")
                        st.rerun()
                    else:
                        st.error(f"Save nahi hua: {err}")

    elif "Payable Payment" in mode:
        pay_df_quick = get_party_summary(df, PAYABLE_ACC, "payable")
        due_payables = pay_df_quick[pay_df_quick["Dena Baki"] > 0]["Party"].tolist() if not pay_df_quick.empty else []
        payable_parties = list(dict.fromkeys(due_payables + existing_parties))

        with st.form("payable_form", clear_on_submit=True):
            t1, t2, t3 = st.columns(3)
            with t1:
                t_date = st.date_input("Payment Date", date.today())
                from_acc = st.selectbox("Kis Account Se Payment Diya?", LIQUID_ACCOUNTS)
            with t2:
                sel_p = st.selectbox("Kis Broker / Supplier ko Diya?", ["+ New Party"] + payable_parties)
                new_p = st.text_input("Naya Naam (agar list mein nahi hai)")
            with t3:
                t_amt = st.number_input("Paid Amount (₹)", min_value=0.0, step=500.0)
                sel_lr = st.selectbox("LR No. Ref (Optional)", ["None", "+ Type LR"] + existing_lrs, key="pay_lr_sel")
                custom_lr = st.text_input("Naya LR No. (agar '+ Type LR' chuna ho)", key="pay_lr_txt")

            t_det = st.text_input("UTR / Truck / Remarks")

            if st.form_submit_button("✅ Payment Paid Save Karein", use_container_width=True):
                final_p = new_p.strip() if sel_p == "+ New Party" else sel_p
                final_lr = custom_lr.strip() if sel_lr == "+ Type LR" else ("" if sel_lr == "None" else sel_lr)
                if t_amt <= 0:
                    st.error("Amount 0 se zyada hona chahiye.")
                elif not final_p:
                    st.error("Broker / Supplier ka naam select ya type karein.")
                else:
                    note = t_det.strip() or f"Payable paid from {from_acc}"
                    ok, err = add_rows([
                        [str(t_date), "Transfer Out", from_acc, "Payable Paid", note, float(t_amt), final_p, "", final_lr],
                        [str(t_date), "Transfer In", PAYABLE_ACC, "Payable Paid", note, float(t_amt), final_p, "", final_lr]
                    ])
                    if ok:
                        st.success(f"₹ {t_amt:,.2f} ({final_p}) {from_acc} se cut aur Dena Baki se kam ho gaya!")
                        st.rerun()
                    else:
                        st.error(f"Save nahi hua: {err}")

    else:
        with st.form("contra_form", clear_on_submit=True):
            t1, t2, t3 = st.columns(3)
            with t1:
                t_date = st.date_input("Transfer Date", date.today())
                from_acc = st.selectbox("From Account (Paisa Gaya)", LIQUID_ACCOUNTS, index=0)
            with t2:
                to_acc = st.selectbox("To Account (Paisa Aaya)", LIQUID_ACCOUNTS, index=1 if len(LIQUID_ACCOUNTS) > 1 else 0)
                t_amt = st.number_input("Transfer Amount (₹)", min_value=0.0, step=500.0)
            with t3:
                t_det = st.text_input("Remarks (e.g., NEFT / ATM / Cash Deposit)")

            if st.form_submit_button("🔄 Transfer Save Karein", use_container_width=True):
                if from_acc == to_acc:
                    st.error("From Account aur To Account alag-alag hone chahiye.")
                elif t_amt <= 0:
                    st.error("Amount 0 se zyada hona chahiye.")
                else:
                    note = t_det.strip() or f"{from_acc} to {to_acc}"
                    ok, err = add_rows([
                        [str(t_date), "Transfer Out", from_acc, "Contra Transfer", note, float(t_amt), "", "", ""],
                        [str(t_date), "Transfer In", to_acc, "Contra Transfer", note, float(t_amt), "", "", ""]
                    ])
                    if ok:
                        st.success(f"₹ {t_amt:,.2f} {from_acc} se {to_acc} mein transfer ho gaya!")
                        st.rerun()
                    else:
                        st.error(f"Save nahi hua: {err}")

# ==========================================
# TAB 4: PARTY-WISE OUTSTANDING & LEDGER
# ==========================================
with tab3:
    rec_summary = get_party_summary(df, RECEIVABLE_ACC, "receivable")
    pay_summary = get_party_summary(df, PAYABLE_ACC, "payable")

    only_due = st.checkbox("Sirf Baki (Non-Zero) Parties dikhayein", value=True)

    col_r, col_p = st.columns(2)
    with col_r:
        st.subheader("📥 Lena Baki (Party Udhaar)")
        view_r = rec_summary[rec_summary["Lena Baki"].abs() > 0.01] if (only_due and not rec_summary.empty) else rec_summary
        if view_r.empty:
            st.info("Koi Lena Baki nahi hai.")
        else:
            st.dataframe(
                view_r.style.format({
                    "Opening": "₹ {:,.2f}",
                    "Total Billed": "₹ {:,.2f}",
                    "Received": "₹ {:,.2f}",
                    "Lena Baki": "₹ {:,.2f}"
                }),
                use_container_width=True,
                hide_index=True
            )
            st.download_button(
                "📥 Download Lena Baki CSV",
                view_r.to_csv(index=False).encode("utf-8"),
                "Party_Lena_Baki.csv",
                "text/csv"
            )

    with col_p:
        st.subheader("📤 Dena Baki (Broker / Supplier)")
        view_p = pay_summary[pay_summary["Dena Baki"].abs() > 0.01] if (only_due and not pay_summary.empty) else pay_summary
        if view_p.empty:
            st.info("Koi Dena Baki nahi hai.")
        else:
            st.dataframe(
                view_p.style.format({
                    "Opening": "₹ {:,.2f}",
                    "Udhaar Kharch": "₹ {:,.2f}",
                    "Paid": "₹ {:,.2f}",
                    "Dena Baki": "₹ {:,.2f}"
                }),
                use_container_width=True,
                hide_index=True
            )
            st.download_button(
                "📥 Download Dena Baki CSV",
                view_p.to_csv(index=False).encode("utf-8"),
                "Party_Dena_Baki.csv",
                "text/csv"
            )

    st.divider()
    st.subheader("🔍 Individual Party Statement (Ledger)")
    if not existing_parties:
        st.info("Abhi kisi entry mein Party ka naam add nahi hua hai.")
    else:
        sel_ledger_party = st.selectbox("Party Select Karein", existing_parties, key="party_ledger_sel")
        p_df = df[df["Party"] == sel_ledger_party].copy()
        p_rec_bal = calc_balance(p_df, RECEIVABLE_ACC)
        p_pay_bal = calc_payable(p_df)
        p_tot_inc = p_df[p_df["Type"] == "Income"]["Amount"].sum()

        pl1, pl2, pl3 = st.columns(3)
        pl1.metric("Total Billing (Income)", f"₹ {p_tot_inc:,.2f}")
        pl2.metric("Abhi Lena Baki", f"₹ {p_rec_bal:,.2f}")
        pl3.metric("Abhi Dena Baki", f"₹ {p_pay_bal:,.2f}")

        st.dataframe(p_df.iloc[::-1].reset_index(drop=True), use_container_width=True)

# ==========================================
# TAB 5: VEHICLE-WISE PROFIT REPORT (OWN 3 ONLY)
# ==========================================
with tab4:
    if ie_df.empty:
        st.info("Abhi koi Income ya Expense entry nahi hai.")
    else:
        month_choices = ["All Months"] + available_months
        sel_v_month = st.selectbox("Month Filter", month_choices, key="veh_month_filter")

        veh_df, veh_ie_sub = get_vehicle_profit(ie_df, sel_v_month)

        st.subheader(f"🚛 Own Vehicle Profit ({sel_v_month})")
        st.caption("Is table mein sirf aapki 3 apni gaadiyan dikhti hain: GJ06ZZ0891, GJ19Y8653, aur GJ12BX4717.")
        if veh_df.empty:
            st.info("Is mahine mein apni 3 gaadiyon ki koi entry nahi hai.")
        else:
            st.dataframe(
                veh_df.style.format({
                    "Income": "₹ {:,.2f}",
                    "Expense": "₹ {:,.2f}",
                    "Net Profit": "₹ {:,.2f}",
                    "Margin %": "{:.1f}%"
                }),
                use_container_width=True,
                hide_index=True
            )

            st.bar_chart(veh_df.set_index("Vehicle")[["Income", "Expense", "Net Profit"]])

            st.download_button(
                "📥 Download Vehicle Profit CSV",
                veh_df.to_csv(index=False).encode("utf-8"),
                f"Vehicle_Profit_{sel_v_month.replace(' ', '_')}.csv",
                "text/csv"
            )

            st.divider()
            st.subheader("🔧 Ek Gaadi ka Detailed Kharch & Trips")
            sel_one_veh = st.selectbox("Gaadi Select Karein", veh_df["Vehicle"].tolist(), key="single_veh_sel")
            v_sub = veh_ie_sub[veh_ie_sub["VehicleLabel"] == sel_one_veh]

            v_inc = v_sub[v_sub["Type"] == "Income"]["Amount"].sum()
            v_exp = v_sub[v_sub["Type"] == "Expense"]["Amount"].sum()
            vc1, vc2, vc3 = st.columns(3)
            vc1.metric(f"{sel_one_veh} Income", f"₹ {v_inc:,.2f}")
            vc2.metric(f"{sel_one_veh} Expense", f"₹ {v_exp:,.2f}")
            vc3.metric(f"{sel_one_veh} Net Profit", f"₹ {(v_inc - v_exp):,.2f}")

            v_cat = (
                v_sub.groupby(["Type", "Category"], as_index=False)["Amount"]
                .sum()
                .sort_values(["Type", "Amount"], ascending=[True, False])
            )
            st.dataframe(
                v_cat.style.format({"Amount": "₹ {:,.2f}"}),
                use_container_width=True,
                hide_index=True
            )

            with st.expander(f"📋 {sel_one_veh} ki Saari Entries Dekhein"):
                st.dataframe(
                    v_sub[["Date", "LR_No", "Type", "Account", "Category", "Party", "Details", "Amount"]].iloc[::-1].reset_index(drop=True),
                    use_container_width=True
                )

# ==========================================
# TAB 6: MONTHLY PROFIT REPORT (ACCRUAL)
# ==========================================
with tab5:
    if monthly_df.empty:
        st.info("Abhi koi Income ya Expense entry nahi hai. Opening Balance aur Transfer/Vasooli profit mein double count nahi hote.")
    else:
        st.subheader("Month-wise Accrual Income, Expense & Net Profit")
        display_m = monthly_df[["Month", "Income", "Expense", "Profit"]].copy()
        st.dataframe(
            display_m.style.format({
                "Income": "₹ {:,.2f}",
                "Expense": "₹ {:,.2f}",
                "Profit": "₹ {:,.2f}"
            }),
            use_container_width=True,
            hide_index=True
        )

        chart_df = monthly_df.sort_values("MonthKey").set_index("Month")[["Income", "Expense", "Profit"]]
        st.bar_chart(chart_df)

        st.divider()

        sel_month = st.selectbox("Kisi ek mahine ka Category-wise hisab dekhein", available_months)
        m_sub = ie_df[ie_df["Month"] == sel_month]

        m_inc = m_sub[m_sub["Type"] == "Income"]["Amount"].sum()
        m_exp = m_sub[m_sub["Type"] == "Expense"]["Amount"].sum()
        m_prof = m_inc - m_exp

        mc1, mc2, mc3 = st.columns(3)
        mc1.metric(f"{sel_month} Income", f"₹ {m_inc:,.2f}")
        mc2.metric(f"{sel_month} Expense", f"₹ {m_exp:,.2f}")
        mc3.metric(f"{sel_month} Net Profit", f"₹ {m_prof:,.2f}")

        cat_summary = (
            m_sub.groupby(["Type", "Category"], as_index=False)["Amount"]
            .sum()
            .sort_values(["Type", "Amount"], ascending=[True, False])
        )
        st.dataframe(
            cat_summary.style.format({"Amount": "₹ {:,.2f}"}),
            use_container_width=True,
            hide_index=True
        )

        st.download_button(
            "📥 Download Monthly Profit CSV",
            display_m.to_csv(index=False).encode("utf-8"),
            "Monthly_Profit_Report.csv",
            "text/csv"
        )

# ==========================================
# TAB 7: PASSBOOK & FILTER (WITH MONTH + LR NO.)
# ==========================================
with tab6:
    if df_m.empty:
        st.info("Abhi koi entry nahi hai. Pehle har account ka Opening Balance add karein.")
    else:
        f1, f2, f3 = st.columns(3)
        with f1:
            pb_month_options = ["All Months"] + available_months
            pb_month_filter = st.selectbox("Filter Month", pb_month_options, key="pb_month_filter")
        with f2:
            acc_filter = st.selectbox("Filter Account", ["All"] + ALL_ACCOUNTS)
        with f3:
            type_filter = st.selectbox("Filter Type", ["All", "Income", "Expense", "Opening Balance", "Transfer In", "Transfer Out"])

        f4, f5, f6 = st.columns(3)
        with f4:
            party_filter = st.selectbox("Filter Party", ["All"] + existing_parties)
        with f5:
            veh_filter = st.selectbox("Filter Vehicle", ["All"] + VEHICLE_DROPDOWN_OPTIONS)
        with f6:
            lr_filter = st.selectbox("Filter LR No.", ["All"] + existing_lrs)

        search_txt = st.text_input("Search Details / Remarks / LR")

        view = df_m.copy()
        if pb_month_filter != "All Months":
            view = view[view["Month"] == pb_month_filter]
        if acc_filter != "All":
            view = view[view["Account"] == acc_filter]
        if type_filter != "All":
            view = view[view["Type"] == type_filter]
        if party_filter != "All":
            view = view[view["Party"] == party_filter]
        if veh_filter != "All":
            view = view[view["Vehicle"] == veh_filter]
        if lr_filter != "All":
            view = view[view["LR_No"] == lr_filter]
        if search_txt.strip():
            mask = (
                view["Details"].astype(str).str.contains(search_txt.strip(), case=False, na=False)
                | view["LR_No"].astype(str).str.contains(search_txt.strip(), case=False, na=False)
            )
            view = view[mask]

        view_display = view[COLUMNS].iloc[::-1].reset_index(drop=True)
        st.dataframe(view_display, use_container_width=True)

        st.download_button(
            "📥 Download Excel/CSV",
            view_display.to_csv(index=False).encode("utf-8"),
            f"Passbook_{pb_month_filter.replace(' ', '_')}_{acc_filter}.csv",
            "text/csv"
        )
