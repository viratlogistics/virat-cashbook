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

# Yahan apne saare accounts rakhein (naya bank jodne ke liye bas naam add karein)
ACCOUNTS = [
    "Cash",
    "Bank of Baroda",
    "Bank of Baroda Kim",
    "ICICI Bank",
    "IDFC First Bank"
]
BANK_ACCOUNTS = [acc for acc in ACCOUNTS if acc != "Cash"]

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
    return client.open(SHEET_NAME).worksheet(TAB_NAME)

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

def calc_balance(df, account):
    if df.empty:
        return 0.0
    sub = df[df["Account"] == account]
    inflow = sub[sub["Type"].isin(["Opening Balance", "Income", "Transfer In"])]["Amount"].sum()
    outflow = sub[sub["Type"].isin(["Expense", "Transfer Out"])]["Amount"].sum()
    return inflow - outflow

def get_monthly_summary(df):
    if df.empty:
        return pd.DataFrame(columns=["MonthKey", "Month", "Income", "Expense", "Profit"]), pd.DataFrame()
    ie_df = df[df["Type"].isin(["Income", "Expense"])].copy()
    if ie_df.empty:
        return pd.DataFrame(columns=["MonthKey", "Month", "Income", "Expense", "Profit"]), pd.DataFrame()

    try:
        ie_df["ParsedDate"] = pd.to_datetime(ie_df["Date"], errors="coerce", format="mixed")
    except Exception:
        ie_df["ParsedDate"] = pd.to_datetime(ie_df["Date"], errors="coerce")

    ie_df = ie_df.dropna(subset=["ParsedDate"])
    if ie_df.empty:
        return pd.DataFrame(columns=["MonthKey", "Month", "Income", "Expense", "Profit"]), pd.DataFrame()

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

# --- LIVE SUMMARY BALANCES ---
cash_bal = calc_balance(df, "Cash")
bank_balances = {bank: calc_balance(df, bank) for bank in BANK_ACCOUNTS}
total_bank_bal = sum(bank_balances.values())
total_bal = cash_bal + total_bank_bal

total_inc = df[df["Type"] == "Income"]["Amount"].sum() if not df.empty else 0.0
total_exp = df[df["Type"] == "Expense"]["Amount"].sum() if not df.empty else 0.0

curr_month_key = date.today().strftime("%Y-%m")
curr_month_label = date.today().strftime("%b %Y")
curr_row = monthly_df[monthly_df["MonthKey"] == curr_month_key] if not monthly_df.empty else pd.DataFrame()
curr_month_profit = float(curr_row["Profit"].iloc[0]) if not curr_row.empty else 0.0

c1, c2, c3 = st.columns(3)
c1.metric("💵 Cash Balance", f"₹ {cash_bal:,.2f}")
c2.metric("🏦 Total Bank Balance", f"₹ {total_bank_bal:,.2f}")
c3.metric("💼 Grand Total Available", f"₹ {total_bal:,.2f}")

# --- BANK-WISE LIVE BALANCE CARDS ---
if BANK_ACCOUNTS:
    st.caption("🏦 Bank-wise Live Balance")
    b_cols = st.columns(len(BANK_ACCOUNTS))
    for i, bank in enumerate(BANK_ACCOUNTS):
        b_cols[i].metric(bank, f"₹ {bank_balances[bank]:,.2f}")

c4, c5, c6, c7 = st.columns(4)
c4.metric("📈 Total Income", f"₹ {total_inc:,.2f}")
c5.metric("📉 Total Expense", f"₹ {total_exp:,.2f}")
c6.metric("📊 Overall Profit", f"₹ {(total_inc - total_exp):,.2f}")
c7.metric(f"🗓️ {curr_month_label} Profit", f"₹ {curr_month_profit:,.2f}")

st.divider()

# --- 4 SIMPLE TABS ---
tab1, tab2, tab3, tab4 = st.tabs([
    "➕ Income / Expense",
    "🔄 Account Transfer",
    "📊 Monthly Profit",
    "📒 Passbook"
])

# TAB 1: INCOME / EXPENSE / OPENING BALANCE
with tab1:
    with st.form("entry_form", clear_on_submit=True):
        col1, col2, col3 = st.columns(3)
        with col1:
            e_date = st.date_input("Date", date.today())
            e_type = st.selectbox("Entry Type", ["Income", "Expense", "Opening Balance"])
        with col2:
            e_acc = st.selectbox("Account", ACCOUNTS)
            e_cat = st.selectbox(
                "Category",
                ["Freight / Billing", "Diesel", "Toll / FASTag", "Driver Kharch",
                 "Repair & Maintenance", "Office Expense", "Salary", "Opening Balance", "Other"]
            )
        with col3:
            e_amt = st.number_input("Amount (₹)", min_value=0.0, step=100.0)
            e_det = st.text_input("Party Name / Details")

        if st.form_submit_button("💾 Save Entry", use_container_width=True):
            if e_amt > 0:
                add_rows([[str(e_date), e_type, e_acc, e_cat, e_det.strip(), float(e_amt)]])
                st.success(f"Saved: {e_type} ({e_acc}) - ₹ {e_amt:,.2f}")
                st.rerun()
            else:
                st.error("Amount 0 se zyada hona chahiye.")

# TAB 2: CONTRA (CASH <-> BANK & BANK <-> BANK)
with tab2:
    with st.form("transfer_form", clear_on_submit=True):
        t1, t2, t3 = st.columns(3)
        with t1:
            t_date = st.date_input("Transfer Date", date.today())
            from_acc = st.selectbox("From Account (Paisa Gaya)", ACCOUNTS, index=0)
        with t2:
            to_acc = st.selectbox("To Account (Paisa Aaya)", ACCOUNTS, index=1 if len(ACCOUNTS) > 1 else 0)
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
                    [str(t_date), "Transfer Out", from_acc, "Contra Transfer", note, float(t_amt)],
                    [str(t_date), "Transfer In", to_acc, "Contra Transfer", note, float(t_amt)]
                ])
                st.success(f"₹ {t_amt:,.2f} {from_acc} se {to_acc} mein transfer ho gaya!")
                st.rerun()

# TAB 3: MONTHLY PROFIT REPORT
with tab3:
    if monthly_df.empty:
        st.info("Abhi koi Income ya Expense entry nahi hai. Opening Balance aur Transfer profit mein count nahi hote.")
    else:
        st.subheader("Month-wise Income, Expense & Net Profit")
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

        # Chart (purane se naye month ke order mein)
        chart_df = monthly_df.sort_values("MonthKey").set_index("Month")[["Income", "Expense", "Profit"]]
        st.bar_chart(chart_df)

        st.divider()

        # Specific month ka Category-wise breakdown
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
            acc_filter = st.selectbox("Filter Account", ["All"] + ACCOUNTS)
        with f2:
            type_filter = st.selectbox("Filter Type", ["All", "Income", "Expense", "Opening Balance", "Transfer In", "Transfer Out"])
        with f3:
            search_txt = st.text_input("Search Party / Details")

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
