import streamlit as st
import pandas as pd
import gspread
from google.oauth2.service_account import Credentials
from datetime import date

st.set_page_config(page_title="Cash & Bank Book", page_icon="💰", layout="wide")

# --- SETTINGS ---
SHEET_NAME = "Virat_Logistics_Data"
TAB_NAME = "CashBook"
COLUMNS = ["Date", "Type", "Account", "Category", "Details", "Amount"]

# Cash aur Bank Accounts (naya bank jodne ke liye bas yahan naam add karein)
BANK_ACCOUNTS = [
    "Bank of Baroda",
    "Bank of Baroda Kim",
    "ICICI Bank",
    "IDFC First Bank"
]
LIQUID_ACCOUNTS = ["Cash"] + BANK_ACCOUNTS

# Accrual Accounts (Market Udhaari aur Dena Baki)
RECEIVABLE_ACC = "Party Udhaar (Receivable)"
PAYABLE_ACC = "Dena Baki (Payable)"
ALL_ACCOUNTS = LIQUID_ACCOUNTS + [RECEIVABLE_ACC, PAYABLE_ACC]

CATEGORIES = [
    "Freight / Billing",
    "Hired Truck Bhada",
    "Diesel",
    "Toll / FASTag",
    "Driver Kharch",
    "Repair & Maintenance",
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
        return spreadsheet.worksheet(TAB_NAME)
    except gspread.exceptions.WorksheetNotFound:
        ws = spreadsheet.add_worksheet(title=TAB_NAME, rows="1000", cols="10")
        ws.append_row(COLUMNS)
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
    df["Type"] = df["Type"].astype(str).str.strip()
    df["Account"] = df["Account"].astype(str).str.strip()
    df["Category"] = df["Category"].astype(str).str.strip()
    df["Amount"] = pd.to_numeric(df["Amount"], errors="coerce").fillna(0.0)
    return df

def add_rows(rows):
    sheet = get_sheet()
    for r in rows:
        sheet.append_row(r)
    st.cache_data.clear()

# Cash, Bank aur Receivable (Lena Baki) ka balance
def calc_balance(df, account):
    if df.empty:
        return 0.0
    sub = df[df["Account"] == account]
    inflow = sub[sub["Type"].isin(["Opening Balance", "Income", "Transfer In"])]["Amount"].sum()
    outflow = sub[sub["Type"].isin(["Expense", "Transfer Out"])]["Amount"].sum()
    return inflow - outflow

# Payable (Dena Baki) ka balance: Udhaar kharch badhata hai, Payment ghatata hai
def calc_payable(df):
    if df.empty:
        return 0.0
    sub = df[df["Account"] == PAYABLE_ACC]
    added = sub[sub["Type"].isin(["Opening Balance", "Expense", "Transfer Out"])]["Amount"].sum()
    paid = sub[sub["Type"].isin(["Transfer In", "Income"])]["Amount"].sum()
    return added - paid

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

# Row 3: Market Udhaari & Dena Baki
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

# --- 4 SIMPLE TABS ---
tab1, tab2, tab3, tab4 = st.tabs([
    "➕ Income / Expense",
    "🔄 Vasooli / Payment / Transfer",
    "📊 Monthly Profit",
    "📒 Passbook"
])

# TAB 1: INCOME / EXPENSE / OPENING BALANCE
with tab1:
    st.caption("💡 Credit/Billing trip ke liye Account mein **Party Udhaar (Receivable)** chunein. Udhaar kharch (jaise hired truck/diesel baad mein dena) ke liye **Dena Baki (Payable)** chunein.")
    with st.form("entry_form", clear_on_submit=True):
        col1, col2, col3 = st.columns(3)
        with col1:
            e_date = st.date_input("Date", date.today())
            e_type = st.selectbox("Entry Type", ["Income", "Expense", "Opening Balance"])
        with col2:
            e_acc = st.selectbox("Account", ALL_ACCOUNTS)
            e_cat = st.selectbox("Category", CATEGORIES)
        with col3:
            e_amt = st.number_input("Amount (₹)", min_value=0.0, step=100.0)
            e_det = st.text_input("Party / Truck / Details")

        if st.form_submit_button("💾 Save Entry", use_container_width=True):
            if e_amt > 0:
                add_rows([[str(e_date), e_type, e_acc, e_cat, e_det.strip(), float(e_amt)]])
                st.success(f"Saved: {e_type} ({e_acc}) - ₹ {e_amt:,.2f}")
                st.rerun()
            else:
                st.error("Amount 0 se zyada hona chahiye.")

# TAB 2: SETTLEMENT (UDHAAR VASOOLI, PAYABLE PAYMENT, CONTRA TRANSFER)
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

    with st.form("transfer_form", clear_on_submit=True):
        t1, t2, t3 = st.columns(3)

        if "Udhaar Vasooli" in mode:
            with t1:
                t_date = st.date_input("Payment Date", date.today())
                to_acc = st.selectbox("Kis Account Mein Paisa Aaya?", LIQUID_ACCOUNTS)
            with t2:
                t_amt = st.number_input("Received Amount (₹)", min_value=0.0, step=500.0)
            with t3:
                t_det = st.text_input("Party Name / Bill Ref")

            if st.form_submit_button("✅ Payment Receive Save Karein", use_container_width=True):
                if t_amt > 0:
                    note = t_det.strip() or f"Udhaar received in {to_acc}"
                    add_rows([
                        [str(t_date), "Transfer Out", RECEIVABLE_ACC, "Udhaar Received", note, float(t_amt)],
                        [str(t_date), "Transfer In", to_acc, "Udhaar Received", note, float(t_amt)]
                    ])
                    st.success(f"₹ {t_amt:,.2f} {to_acc} mein add aur Party Udhaar se kam ho gaya!")
                    st.rerun()
                else:
                    st.error("Amount 0 se zyada hona chahiye.")

        elif "Payable Payment" in mode:
            with t1:
                t_date = st.date_input("Payment Date", date.today())
                from_acc = st.selectbox("Kis Account Se Payment Diya?", LIQUID_ACCOUNTS)
            with t2:
                t_amt = st.number_input("Paid Amount (₹)", min_value=0.0, step=500.0)
            with t3:
                t_det = st.text_input("Broker / Supplier / Truck Details")

            if st.form_submit_button("✅ Payment Paid Save Karein", use_container_width=True):
                if t_amt > 0:
                    note = t_det.strip() or f"Payable paid from {from_acc}"
                    add_rows([
                        [str(t_date), "Transfer Out", from_acc, "Payable Paid", note, float(t_amt)],
                        [str(t_date), "Transfer In", PAYABLE_ACC, "Payable Paid", note, float(t_amt)]
                    ])
                    st.success(f"₹ {t_amt:,.2f} {from_acc} se cut aur Dena Baki se kam ho gaya!")
                    st.rerun()
                else:
                    st.error("Amount 0 se zyada hona chahiye.")

        else:
            with t1:
                t_date = st.date_input("Transfer Date", date.today())
                from_acc = st.selectbox("From Account (Paisa Gaya)", LIQUID_ACCOUNTS, index=0)
            with t2:
                to_acc = st.selectbox("To Account (Paisa Aaya)", LIQUID_ACCOUNTS, index=1 if len(LIQUID_ACCOUNTS) > 1 else 0)
                t_amt = st.number_input("Transfer Amount (₹)", min_value=0.0, step=500.0)
            with t3:
                t_det = st.text_input("Remarks (e.g., NEFT / ATM / Deposit)")

            if st.form_submit_button("🔄 Transfer Save Karein", use_container_width=True):
                if from_acc == to_acc:
                    st.error("From Account aur To Account alag-alag hone chahiye.")
                elif t_amt <= 0:
                    st.error("Amount 0 se zyada hona chahiye.")
                else:
                    note = t_det.strip() or f"{from_acc} to {to_acc}"
                    add_rows([
                        [str(t_date), "Transfer Out", from_acc, "Contra Transfer", note, float(t_amt)],
                        [str(t_date), "Transfer In", to_acc, "Contra Transfer", note, float(t_amt)]
                    ])
                    st.success(f"₹ {t_amt:,.2f} {from_acc} se {to_acc} mein transfer ho gaya!")
                    st.rerun()

# TAB 3: MONTHLY PROFIT REPORT (ACCRUAL BASIS)
with tab3:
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

        csv_m = display_m.to_csv(index=False).encode("utf-8")
        st.download_button("📥 Download Monthly Profit CSV", csv_m, "Monthly_Profit_Report.csv", "text/csv")

# TAB 4: PASSBOOK & FILTER
with tab4:
    if df.empty:
        st.info("Abhi koi entry nahi hai. Pehle har account ka Opening Balance add karein.")
    else:
        f1, f2, f3 = st.columns(3)
        with f1:
            acc_filter = st.selectbox("Filter Account", ["All"] + ALL_ACCOUNTS)
        with f2:
            type_filter = st.selectbox("Filter Type", ["All", "Income", "Expense", "Opening Balance", "Transfer In", "Transfer Out"])
        with f3:
            search_txt = st.text_input("Search Party / Truck / Details")

        view = df.copy()
        if acc_filter != "All":
            view = view[view["Account"] == acc_filter]
        if type_filter != "All":
            view = view[view["Type"] == type_filter]
        if search_txt.strip():
            view = view[view["Details"].astype(str).str.contains(search_txt.strip(), case=False, na=False)]

        view = view.iloc[::-1].reset_index(drop=True)
        st.dataframe(view, use_container_width=True)

        csv = view.to_csv(index=False).encode("utf-8")
        st.download_button("📥 Download Excel/CSV", csv, f"Passbook_{acc_filter}.csv", "text/csv")
