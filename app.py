import streamlit as st
import pandas as pd
import gspread
from google.oauth2.service_account import Credentials
from datetime import date

st.set_page_config(page_title="Virat Logistics CashBook", page_icon="💰", layout="wide")

# --- SETTINGS ---
SHEET_NAME = "Virat_Logistics_Data"
TAB_NAME = "CashBook"
COLUMNS = ["Date", "Type", "Account", "Category", "Details", "Amount", "Party", "Vehicle"]

# Bank Accounts (naya bank jodne ke liye yahan naam add karein)
BANK_ACCOUNTS = [
    "Bank of Baroda",
    "Bank of Baroda Kim",
    "ICICI Bank",
    "IDFC First Bank"
]
LIQUID_ACCOUNTS = ["Cash"] + BANK_ACCOUNTS

# Accrual Accounts
RECEIVABLE_ACC = "Party Udhaar (Receivable)"
PAYABLE_ACC = "Dena Baki (Payable)"
ALL_ACCOUNTS = LIQUID_ACCOUNTS + [RECEIVABLE_ACC, PAYABLE_ACC]

# Default Vehicles (baaki trucks aap yahan ya seedha app ke andar se add kar sakte hain)
DEFAULT_VEHICLES = [
    "Office / General",
    "GJ12BX4717",
    "Market / Hired Truck"
]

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
        ws = spreadsheet.add_worksheet(title=TAB_NAME, rows="1000", cols="10")
        ws.append_row(COLUMNS)
        return ws

    # Agar G1 (Party) aur H1 (Vehicle) missing hon toh khud add kar dega
    headers = ws.row_values(1)
    if not headers:
        ws.append_row(COLUMNS)
    elif len(headers) < len(COLUMNS):
        for idx in range(len(headers), len(COLUMNS)):
            ws.update_cell(1, idx + 1, COLUMNS[idx])
    return ws

@st.cache_data(ttl=15)
def load_data():
    sheet = get_sheet()
    data = sheet.get_all_records()
    if not data:
        return pd.DataFrame(columns=COLUMNS)
    df = pd.DataFrame(data)
    for col in COLUMNS:
        if col not in df.columns:
            df[col] = ""
    df = df[COLUMNS]
    for txt_col in ["Date", "Type", "Account", "Category", "Details", "Party", "Vehicle"]:
        df[txt_col] = (
            df[txt_col]
            .fillna("")
            .astype(str)
            .str.strip()
            .replace({"nan": "", "None": ""})
        )
    df["Amount"] = pd.to_numeric(df["Amount"], errors="coerce").fillna(0.0)
    return df

def add_rows(rows):
    sheet = get_sheet()
    for r in rows:
        sheet.append_row(r)
    st.cache_data.clear()

# --- BALANCE & REPORT CALCULATIONS ---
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
    ie_df = df[df["Type"].isin(["Income", "Expense"])].copy()
    if ie_df.empty:
        return empty_m, pd.DataFrame()

    try:
        ie_df["ParsedDate"] = pd.to_datetime(ie_df["Date"], errors="coerce", format="mixed")
    except Exception:
        ie_df["ParsedDate"] = pd.to_datetime(ie_df["Date"], errors="coerce")

    ie_df = ie_df.dropna(subset=["ParsedDate"])
    if ie_df.empty:
        return empty_m, pd.DataFrame()

    ie_df["MonthKey"] = ie_df["ParsedDate"].dt.strftime("%Y-%m")
    ie_df["Month"] = ie_df["ParsedDate"].dt.strftime("%b %Y")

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

    sub["VehicleLabel"] = sub["Vehicle"].apply(lambda x: x if x else "Office / General")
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
monthly_df, ie_df = get_monthly_summary(df)

# Existing Parties & Vehicles list (auto-detected from sheet, zero Masters tab needed)
existing_parties = sorted([p for p in df["Party"].unique().tolist() if p]) if not df.empty else []
sheet_vehicles = [v for v in df["Vehicle"].unique().tolist() if v] if not df.empty else []
all_vehicles = list(dict.fromkeys(DEFAULT_VEHICLES + sorted(sheet_vehicles)))

# --- LIVE BALANCES ---
cash_bal = calc_balance(df, "Cash")
bank_balances = {bank: calc_balance(df, bank) for bank in BANK_ACCOUNTS}
total_bank_bal = sum(bank_balances.values())
total_liquid = cash_bal + total_bank_bal

receivable_bal = calc_balance(df, RECEIVABLE_ACC)
payable_bal = calc_payable(df)
net_position = total_liquid + receivable_bal - payable_bal

total_inc = df[df["Type"] == "Income"]["Amount"].sum() if not df.empty else 0.0
total_exp = df[df["Type"] == "Expense"]["Amount"].sum() if not df.empty else 0.0

curr_month_key = date.today().strftime("%Y-%m")
curr_month_label = date.today().strftime("%b %Y")
curr_row = monthly_df[monthly_df["MonthKey"] == curr_month_key] if not monthly_df.empty else pd.DataFrame()
curr_month_profit = float(curr_row["Profit"].iloc[0]) if not curr_row.empty else 0.0

# Row 1: Cash & Bank Total
c1, c2, c3 = st.columns(3)
c1.metric("💵 Cash Balance", f"₹ {cash_bal:,.2f}")
c2.metric("🏦 Total Bank Balance", f"₹ {total_bank_bal:,.2f}")
c3.metric("💼 Total Cash + Bank", f"₹ {total_liquid:,.2f}")

# Row 2: Bank-wise Live Cards
if BANK_ACCOUNTS:
    st.caption("🏦 Bank-wise Live Balance")
    b_cols = st.columns(len(BANK_ACCOUNTS))
    for i, bank in enumerate(BANK_ACCOUNTS):
        b_cols[i].metric(bank, f"₹ {bank_balances[bank]:,.2f}")

# Row 3: Market Udhaari & Net Position
st.caption("📋 Market Udhaari & Net Position (Accrual)")
u1, u2, u3 = st.columns(3)
u1.metric("📥 Lena Baki (Party Udhaar)", f"₹ {receivable_bal:,.2f}")
u2.metric("📤 Dena Baki (Payable)", f"₹ {payable_bal:,.2f}")
u3.metric("⚖️ Net Position", f"₹ {net_position:,.2f}", help="Cash + Bank + Lena Baki - Dena Baki")

# Row 4: Accrual Profit Summary
st.caption("📊 Accrual Profit & Loss (Billing Basis)")
p1, p2, p3, p4 = st.columns(4)
p1.metric("📈 Total Income", f"₹ {total_inc:,.2f}")
p2.metric("📉 Total Expense", f"₹ {total_exp:,.2f}")
p3.metric("📊 Overall Profit", f"₹ {(total_inc - total_exp):,.2f}")
p4.metric(f"🗓️ {curr_month_label} Profit", f"₹ {curr_month_profit:,.2f}")

st.divider()

# --- 6 SIMPLE TABS ---
tab1, tab2, tab3, tab4, tab5, tab6 = st.tabs([
    "➕ Entry",
    "🔄 Vasooli / Transfer",
    "👥 Party Outstanding",
    "🚛 Vehicle Profit",
    "📊 Monthly Profit",
    "📒 Passbook"
])

# ==========================================
# TAB 1: INCOME / EXPENSE / OPENING BALANCE
# ==========================================
with tab1:
    st.caption("💡 Credit/Billing trip ke liye Account mein **Party Udhaar (Receivable)** aur udhaar kharch ke liye **Dena Baki (Payable)** chunein.")
    with st.form("entry_form", clear_on_submit=True):
        col1, col2, col3 = st.columns(3)
        with col1:
            e_date = st.date_input("Date", date.today())
            e_type = st.selectbox("Entry Type", ["Income", "Expense", "Opening Balance"])
            e_acc = st.selectbox("Account", ALL_ACCOUNTS)
        with col2:
            e_cat = st.selectbox("Category", CATEGORIES)
            party_options = ["None / General", "+ New Party"] + existing_parties
            sel_party = st.selectbox("Select Party (Optional / Udhaar ke liye zaroori)", party_options)
            new_party = st.text_input("Nayi Party ka Naam (agar '+ New Party' chuna ho)")
        with col3:
            e_amt = st.number_input("Amount (₹)", min_value=0.0, step=100.0)
            veh_options = all_vehicles + ["+ New Vehicle"]
            sel_veh = st.selectbox("Vehicle (Gaadi No.)", veh_options)
            new_veh = st.text_input("Nayi Gaadi No. (agar '+ New Vehicle' chuna ho)")

        e_det = st.text_input("Details / LR No. / Route / Remarks")

        if st.form_submit_button("💾 Save Entry", use_container_width=True):
            final_party = new_party.strip() if sel_party == "+ New Party" else ("" if sel_party == "None / General" else sel_party)
            final_veh = new_veh.strip().upper() if sel_veh == "+ New Vehicle" else sel_veh

            if e_amt <= 0:
                st.error("Amount 0 se zyada hona chahiye.")
            elif e_acc in [RECEIVABLE_ACC, PAYABLE_ACC] and not final_party:
                st.error("Udhaar / Dena Baki entry ke liye Party ka naam select ya type karna zaroori hai.")
            elif sel_veh == "+ New Vehicle" and not final_veh:
                st.error("Nayi Gaadi ka number likhein ya list se select karein.")
            else:
                add_rows([[
                    str(e_date), e_type, e_acc, e_cat,
                    e_det.strip(), float(e_amt), final_party, final_veh
                ]])
                st.success(f"Saved: {e_type} ({e_acc}) - ₹ {e_amt:,.2f}")
                st.rerun()

# ==========================================
# TAB 2: VASOOLI / PAYABLE / CONTRA TRANSFER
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
                t_det = st.text_input("Bill Ref / Cheque / UTR No.")

            if st.form_submit_button("✅ Payment Receive Save Karein", use_container_width=True):
                final_p = new_p.strip() if sel_p == "+ New Party" else sel_p
                if t_amt <= 0:
                    st.error("Amount 0 se zyada hona chahiye.")
                elif not final_p:
                    st.error("Party ka naam select ya type karein.")
                else:
                    note = t_det.strip() or f"Udhaar received in {to_acc}"
                    add_rows([
                        [str(t_date), "Transfer Out", RECEIVABLE_ACC, "Udhaar Received", note, float(t_amt), final_p, ""],
                        [str(t_date), "Transfer In", to_acc, "Udhaar Received", note, float(t_amt), final_p, ""]
                    ])
                    st.success(f"₹ {t_amt:,.2f} ({final_p}) {to_acc} mein add aur Udhaar se kam ho gaya!")
                    st.rerun()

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
                t_det = st.text_input("Ref / Truck / Remarks")

            if st.form_submit_button("✅ Payment Paid Save Karein", use_container_width=True):
                final_p = new_p.strip() if sel_p == "+ New Party" else sel_p
                if t_amt <= 0:
                    st.error("Amount 0 se zyada hona chahiye.")
                elif not final_p:
                    st.error("Broker / Supplier ka naam select ya type karein.")
                else:
                    note = t_det.strip() or f"Payable paid from {from_acc}"
                    add_rows([
                        [str(t_date), "Transfer Out", from_acc, "Payable Paid", note, float(t_amt), final_p, ""],
                        [str(t_date), "Transfer In", PAYABLE_ACC, "Payable Paid", note, float(t_amt), final_p, ""]
                    ])
                    st.success(f"₹ {t_amt:,.2f} ({final_p}) {from_acc} se cut aur Dena Baki se kam ho gaya!")
                    st.rerun()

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
                    add_rows([
                        [str(t_date), "Transfer Out", from_acc, "Contra Transfer", note, float(t_amt), "", ""],
                        [str(t_date), "Transfer In", to_acc, "Contra Transfer", note, float(t_amt), "", ""]
                    ])
                    st.success(f"₹ {t_amt:,.2f} {from_acc} se {to_acc} mein transfer ho gaya!")
                    st.rerun()

# ==========================================
# TAB 3: PARTY-WISE OUTSTANDING & LEDGER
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
        # Transfer double rows ko clean rakhne ke liye: sirf actual account movement dikhayein
        p_rec_bal = calc_balance(p_df, RECEIVABLE_ACC)
        p_pay_bal = calc_payable(p_df)
        p_tot_inc = p_df[p_df["Type"] == "Income"]["Amount"].sum()

        pl1, pl2, pl3 = st.columns(3)
        pl1.metric("Total Billing (Income)", f"₹ {p_tot_inc:,.2f}")
        pl2.metric("Abhi Lena Baki", f"₹ {p_rec_bal:,.2f}")
        pl3.metric("Abhi Dena Baki", f"₹ {p_pay_bal:,.2f}")

        st.dataframe(p_df.iloc[::-1].reset_index(drop=True), use_container_width=True)

# ==========================================
# TAB 4: VEHICLE-WISE PROFIT REPORT
# ==========================================
with tab4:
    if ie_df.empty:
        st.info("Abhi koi Income ya Expense entry nahi hai.")
    else:
        month_choices = ["All Months"] + monthly_df["Month"].tolist()
        sel_v_month = st.selectbox("Month Filter", month_choices, key="veh_month_filter")

        veh_df, veh_ie_sub = get_vehicle_profit(ie_df, sel_v_month)

        st.subheader(f"🚛 Vehicle-wise Profit ({sel_v_month})")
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
                v_sub[["Date", "Type", "Account", "Category", "Party", "Details", "Amount"]].iloc[::-1].reset_index(drop=True),
                use_container_width=True
            )

# ==========================================
# TAB 5: MONTHLY PROFIT REPORT (ACCRUAL)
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

        sel_month = st.selectbox("Kisi ek mahine ka Category-wise hisab dekhein", monthly_df["Month"].tolist())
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
# TAB 6: PASSBOOK & FILTER
# ==========================================
with tab6:
    if df.empty:
        st.info("Abhi koi entry nahi hai. Pehle har account ka Opening Balance add karein.")
    else:
        f1, f2, f3, f4 = st.columns(4)
        with f1:
            acc_filter = st.selectbox("Filter Account", ["All"] + ALL_ACCOUNTS)
        with f2:
            type_filter = st.selectbox("Filter Type", ["All", "Income", "Expense", "Opening Balance", "Transfer In", "Transfer Out"])
        with f3:
            party_filter = st.selectbox("Filter Party", ["All"] + existing_parties)
        with f4:
            veh_filter = st.selectbox("Filter Vehicle", ["All"] + all_vehicles)

        search_txt = st.text_input("Search Details / LR / Remarks")

        view = df.copy()
        if acc_filter != "All":
            view = view[view["Account"] == acc_filter]
        if type_filter != "All":
            view = view[view["Type"] == type_filter]
        if party_filter != "All":
            view = view[view["Party"] == party_filter]
        if veh_filter != "All":
            view = view[view["Vehicle"] == veh_filter]
        if search_txt.strip():
            view = view[view["Details"].astype(str).str.contains(search_txt.strip(), case=False, na=False)]

        view = view.iloc[::-1].reset_index(drop=True)
        st.dataframe(view, use_container_width=True)

        st.download_button(
            "📥 Download Excel/CSV",
            view.to_csv(index=False).encode("utf-8"),
            f"Passbook_{acc_filter}.csv",
            "text/csv"
        )
