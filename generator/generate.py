import uuid
import argparse
import random
from datetime import timedelta, date

import numpy as np
import pandas as pd
from faker import Faker

fake = Faker()

# ── Timeline ──────────────────────────────────────────────────────────────────
START_DATE = date(2025, 1, 1)
END_DATE   = date(2025, 6, 30)

# ── Scale ─────────────────────────────────────────────────────────────────────
N_USERS         = 3000
N_B2B_CLIENTS   = 500
N_AT_RISK       = 75
B2B_USER_SHARE  = 0.70

# ── Archetype weights (A, B, C, D) ────────────────────────────────────────────
ARCHETYPE_WEIGHTS = {"A": 0.12, "B": 0.35, "C": 0.30, "D": 0.23}

# ── Geography ─────────────────────────────────────────────────────────────────
COUNTRIES = ["KE", "NG", "GH", "ZA", "TZ"]
COUNTRY_WEIGHTS = [0.30, 0.25, 0.20, 0.15, 0.10]

# ── Corridors ─────────────────────────────────────────────────────────────────
CORRIDOR_WEIGHTS = {
    "US→KE": 0.22,
    "EU→NG": 0.20,
    "US→GH": 0.12,
    "EU→ZA": 0.10,
    "US→TZ": 0.14,
    "EU→KE": 0.08,
    "US→NG": 0.08,
    "EU→GH": 0.06,
}

CORRIDOR_MARGIN_PROFILE = {
    "US→KE": {"avg_provider_cost_pct": 0.012, "fx_margin_pct": 0.018},
    "EU→NG": {"avg_provider_cost_pct": 0.031, "fx_margin_pct": 0.014},
    "US→GH": {"avg_provider_cost_pct": 0.015, "fx_margin_pct": 0.020},
    "EU→ZA": {"avg_provider_cost_pct": 0.010, "fx_margin_pct": 0.022},
    "US→TZ": {"avg_provider_cost_pct": 0.029, "fx_margin_pct": 0.013},
    "EU→KE": {"avg_provider_cost_pct": 0.013, "fx_margin_pct": 0.019},
    "US→NG": {"avg_provider_cost_pct": 0.018, "fx_margin_pct": 0.017},
    "EU→GH": {"avg_provider_cost_pct": 0.014, "fx_margin_pct": 0.021},
}

# ── Contract tier batch profiles ──────────────────────────────────────────────
TIER_BATCH_PROFILE = {
    "standard":  {"frequency_weeks": 2, "size_min": 5, "size_max": 7},
    "premium":   {"frequency_weeks": 1, "size_min": 7, "size_max": 10},
    "enterprise":{"frequency_weeks": 1, "size_min": 8, "size_max": 14},
}

TIER_WEIGHTS = [0.50, 0.35, 0.15]

# ── Account managers pool ─────────────────────────────────────────────────────
ACCOUNT_MANAGERS = [fake.name() for _ in range(10)]

# ── Providers by origin ───────────────────────────────────────────────────────
US_PROVIDERS = ["wise", "currencycloud", "local_rails"]
US_PROVIDER_WEIGHTS = [0.60, 0.30, 0.10]

EU_PROVIDERS = ["currencycloud", "wise", "local_rails"]
EU_PROVIDER_WEIGHTS = [0.55, 0.35, 0.10]

# ── Helper functions ───────────────────────────────────────────────────────────

def random_date(start: date, end: date) -> date:
    delta = (end - start).days
    return start + timedelta(days=random.randint(0, delta))


def front_loaded_date(start: date, end: date) -> date:
    total_days = (end - start).days
    fraction = np.random.beta(a=1.5, b=4.0)
    return start + timedelta(days=int(fraction * total_days))


def days_elapsed(signup: date, event: date) -> int:
    return (event - signup).days


def draw_corridor(corridors: dict) -> str:
    keys = list(corridors.keys())
    weights = list(corridors.values())
    return random.choices(keys, weights=weights, k=1)[0]


def draw_archetype() -> str:
    archetypes = list(ARCHETYPE_WEIGHTS.keys())
    weights = list(ARCHETYPE_WEIGHTS.values())
    return random.choices(archetypes, weights=weights, k=1)[0]


def assign_personal_amount_mean(archetype: str) -> float:
    if archetype == "A":
        return random.uniform(100, 400)
    elif archetype == "B":
        return random.uniform(80, 600)
    elif archetype == "C":
        return random.uniform(50, 500)
    else:  # D
        return random.uniform(100, 700)


def draw_amount(personal_mean: float, archetype: str) -> float:
    if archetype == "A":
        std = personal_mean * 0.08
        amount = np.random.normal(loc=personal_mean, scale=std)
        floor = personal_mean * 0.85
        return round(max(floor, amount), 2)
    elif archetype == "B":
        std = personal_mean * 0.35
    elif archetype == "C":
        std = personal_mean * 0.40
    else:  # D
        std = personal_mean * 0.30
    amount = np.random.normal(loc=personal_mean, scale=std)
    return round(max(20.0, amount), 2)


def compute_fee(amount: float, is_batch: bool) -> float:
    rate = 0.012 if is_batch else 0.015
    noise = np.random.normal(0, 0.001)
    return round(amount * max(0.008, rate + noise), 2)


def assign_status(is_batch: bool) -> str:
    if is_batch:
        return random.choices(
            ["completed", "failed", "pending"],
            weights=[0.94, 0.04, 0.02], k=1
        )[0]
    else:
        return random.choices(
            ["completed", "failed", "pending"],
            weights=[0.92, 0.05, 0.03], k=1
        )[0]


def batch_size_with_decay(tier: str, week_number: int, at_risk: bool,
                           initial_size: int) -> int:
    if not at_risk:
        noise = int(np.random.normal(0, max(1, initial_size * 0.08)))
        return max(1, initial_size + noise)

    if week_number < 8:
        noise = int(np.random.normal(0, max(1, initial_size * 0.05)))
        return max(1, initial_size + noise)
    elif week_number <= 14:
        decay_fraction = (week_number - 8) / 6
        decayed = initial_size * (1.0 - decay_fraction)
        noise = int(np.random.normal(0, max(0.5, initial_size * 0.03)))
        return max(0, int(decayed + noise))
    else:
        return 0


def draw_provider(corridor: str) -> str:
    if corridor.startswith("US"):
        return random.choices(US_PROVIDERS, weights=US_PROVIDER_WEIGHTS, k=1)[0]
    else:
        return random.choices(EU_PROVIDERS, weights=EU_PROVIDER_WEIGHTS, k=1)[0]


def compute_fx_event(transaction_id: str, corridor: str,
                     amount: float, tx_date: date) -> dict:
    profile = CORRIDOR_MARGIN_PROFILE[corridor]

    base_cost = profile["avg_provider_cost_pct"] * amount
    cost_noise = np.random.normal(0, base_cost * 0.15)
    provider_cost = round(max(0.01, base_cost + cost_noise), 4)

    base_margin = profile["fx_margin_pct"] * amount
    margin_noise = np.random.normal(0, base_margin * 0.10)
    net_fx_margin = round(max(0.01, base_margin + margin_noise), 4)

    execution_ts = tx_date + timedelta(seconds=random.randint(2, 8))

    return {
        "fx_event_id":          str(uuid.uuid4()),
        "transaction_id":       transaction_id,
        "corridor":             corridor,
        "provider":             draw_provider(corridor),
        "provider_cost":        provider_cost,
        "net_fx_margin":        net_fx_margin,
        "execution_timestamp":  execution_ts,
    }

# ── Generate b2b_clients ───────────────────────────────────────────────────────

def generate_b2b_clients() -> pd.DataFrame:
    tiers = random.choices(
        ["standard", "premium", "enterprise"],
        weights=TIER_WEIGHTS,
        k=N_B2B_CLIENTS
    )

    clients = []
    for i in range(N_B2B_CLIENTS):
        clients.append({
            "b2b_client_id":    str(uuid.uuid4()),
            "client_name":      fake.company(),
            "signup_date":      front_loaded_date(START_DATE, END_DATE),
            "primary_corridor": draw_corridor(CORRIDOR_WEIGHTS),
            "contract_tier":    tiers[i],
            "account_manager":  random.choice(ACCOUNT_MANAGERS),
            "_at_risk":         False,
        })

    enterprise_indices = [i for i, c in enumerate(clients)
                          if c["contract_tier"] == "enterprise"]
    other_indices = [i for i, c in enumerate(clients)
                     if c["contract_tier"] != "enterprise"]

    at_risk_from_enterprise = min(len(enterprise_indices), int(N_AT_RISK * 0.6))
    at_risk_from_others = N_AT_RISK - at_risk_from_enterprise

    at_risk_indices = (
        random.sample(enterprise_indices, at_risk_from_enterprise) +
        random.sample(other_indices, at_risk_from_others)
    )

    for i in at_risk_indices:
        clients[i]["_at_risk"] = True

    df = pd.DataFrame(clients)
    return df


# ── Generate users ─────────────────────────────────────────────────────────────

def generate_users(clients_df: pd.DataFrame) -> pd.DataFrame:
    client_ids = clients_df["b2b_client_id"].tolist()

    n_b2b    = int(N_USERS * B2B_USER_SHARE)
    n_direct = N_USERS - n_b2b

    users = []

    min_per_client = 3
    guaranteed_assignments = []
    for cid in client_ids:
        for _ in range(min_per_client):
            guaranteed_assignments.append(cid)
    guaranteed_assignments = guaranteed_assignments[:n_b2b]
    remaining_count = n_b2b - len(guaranteed_assignments)
    random_assignments = [random.choice(client_ids)
                          for _ in range(remaining_count)]
    all_assignments = guaranteed_assignments + random_assignments
    random.shuffle(all_assignments)

    for cid_assigned in all_assignments:
        archetype = draw_archetype()
        users.append({
            "user_id":               str(uuid.uuid4()),
            "signup_date":           front_loaded_date(START_DATE, END_DATE),
            "country_of_residence":  random.choices(
                                         COUNTRIES,
                                         weights=COUNTRY_WEIGHTS,
                                         k=1)[0],
            "b2b_client_id":         cid_assigned,
            "user_segment":          "freelancer_b2b",
            "kyc_tier":              random.choices([1, 2, 3],
                                         weights=[0.50, 0.35, 0.15],
                                         k=1)[0],
            "_archetype":            archetype,
            "_personal_amount_mean": assign_personal_amount_mean(archetype),
        })

    for _ in range(n_direct):
        archetype = draw_archetype()
        users.append({
            "user_id":               str(uuid.uuid4()),
            "signup_date":           front_loaded_date(START_DATE, END_DATE),
            "country_of_residence":  random.choices(
                                         COUNTRIES,
                                         weights=COUNTRY_WEIGHTS,
                                         k=1)[0],
            "b2b_client_id":         None,
            "user_segment":          "freelancer_direct",
            "kyc_tier":              random.choices([1, 2, 3],
                                         weights=[0.50, 0.35, 0.15],
                                         k=1)[0],
            "_archetype":            archetype,
            "_personal_amount_mean": assign_personal_amount_mean(archetype),
        })

    random.shuffle(users)
    df = pd.DataFrame(users)
    return df

# ── Transaction generation helpers ────────────────────────────────────────────

def generate_direct_transactions(user: dict) -> list:
    transactions = []
    archetype = user["_archetype"]
    signup = user["signup_date"]
    personal_mean = user["_personal_amount_mean"]

    if archetype == "A":
        dominant_corridor = draw_corridor(CORRIDOR_WEIGHTS)
        current_date = signup

        while current_date <= END_DATE:
            if current_date < signup:
                current_date += timedelta(days=7)
                continue

            corridor = (
                dominant_corridor
                if random.random() < 0.80
                else draw_corridor(CORRIDOR_WEIGHTS)
            )
            amount = draw_amount(personal_mean, archetype)
            status = assign_status(is_batch=False)

            transactions.append({
                "transaction_id":   str(uuid.uuid4()),
                "user_id":          user["user_id"],
                "b2b_client_id":    None,
                "transaction_date": current_date,
                "corridor":         corridor,
                "amount_usd":       amount,
                "fee_usd":          compute_fee(amount, is_batch=False),
                "status":           status,
                "is_batch":         False,
                "day_of_week":      current_date.strftime("%A"),
            })

            current_date += timedelta(days=7)

        return transactions

    current_date = signup
    day = 0

    while current_date <= END_DATE:

        if archetype == "B":
            interval = int(np.random.normal(loc=12, scale=3.0))
            interval = max(1, interval)

        elif archetype == "C":
            if day > 21:
                break
            if day > 14:
                if random.random() > 0.10:
                    break
                interval = random.randint(14, 21)
            else:
                interval = int(np.random.exponential(scale=6))
                interval = max(2, interval)

        else:  # D
            if day <= 30:
                interval = int(np.random.exponential(scale=60))
            else:
                interval = int(np.random.exponential(scale=18))
            interval = max(1, interval)

        current_date += timedelta(days=interval)
        day += interval

        if current_date > END_DATE:
            break

        corridor = draw_corridor(CORRIDOR_WEIGHTS)
        amount = draw_amount(personal_mean, archetype)
        status = assign_status(is_batch=False)

        transactions.append({
            "transaction_id":   str(uuid.uuid4()),
            "user_id":          user["user_id"],
            "b2b_client_id":    None,
            "transaction_date": current_date,
            "corridor":         corridor,
            "amount_usd":       amount,
            "fee_usd":          compute_fee(amount, is_batch=False),
            "status":           status,
            "is_batch":         False,
            "day_of_week":      current_date.strftime("%A"),
        })

    return transactions


def generate_b2b_transactions(clients_df: pd.DataFrame,
                               users_df: pd.DataFrame) -> list:
    transactions = []

    client_user_map = {}
    b2b_users = users_df[users_df["b2b_client_id"].notna()].to_dict("records")
    for user in b2b_users:
        cid = user["b2b_client_id"]
        client_user_map.setdefault(cid, []).append(user)

    for _, client in clients_df.iterrows():
        cid        = client["b2b_client_id"]
        signup     = client["signup_date"]
        tier       = client["contract_tier"]
        corridor   = client["primary_corridor"]
        at_risk    = client["_at_risk"]
        profile    = TIER_BATCH_PROFILE[tier]
        freq_weeks = profile["frequency_weeks"]

        linked_users = client_user_map.get(cid, [])
        if not linked_users:
            continue

        initial_size = random.randint(profile["size_min"], profile["size_max"])

        if tier == "enterprise":
            batch_weekday = 4  # Friday
        else:
            batch_weekday = random.randint(0, 4)

        current_date = signup
        week_number  = 0

        while current_date <= END_DATE:
            if week_number % freq_weeks == 0:
                size = batch_size_with_decay(tier, week_number, at_risk,
                                             initial_size)

                if size > 0:
                    days_ahead = (batch_weekday - current_date.weekday()) % 7
                    batch_date = current_date + timedelta(days=days_ahead)

                    if batch_date > END_DATE:
                        break

                    # ── Only include users who had signed up by this batch date.
                    # Normalize to plain date for safe comparison regardless of
                    # whether signup_date is a Python date or pandas Timestamp.
                    eligible_users = [
                        u for u in linked_users
                        if pd.Timestamp(u["signup_date"]).date() <= batch_date
                    ]

                    # Nobody eligible yet — skip this batch, don't drop the week.
                    if not eligible_users:
                        current_date += timedelta(weeks=1)
                        week_number  += 1
                        continue

                    # Archetype A users guaranteed one slot each.
                    # Remaining slots filled from non-A eligible users.
                    a_users = [u for u in eligible_users if u["_archetype"] == "A"]
                    non_a   = [u for u in eligible_users if u["_archetype"] != "A"]
                    if not non_a:
                        non_a = eligible_users  # fallback: all eligible

                    guaranteed = a_users
                    extra = size - len(guaranteed)

                    if extra > 0:
                        fill = random.choices(non_a, k=extra)
                    elif extra < 0:
                        guaranteed = random.sample(a_users, size)
                        fill = []
                    else:
                        fill = []

                    batch_users = guaranteed + fill

                    for user in batch_users:
                        amount = draw_amount(
                            user["_personal_amount_mean"],
                            user["_archetype"]
                        )
                        status = assign_status(is_batch=True)

                        transactions.append({
                            "transaction_id":   str(uuid.uuid4()),
                            "user_id":          user["user_id"],
                            "b2b_client_id":    cid,
                            "transaction_date": batch_date,
                            "corridor":         corridor,
                            "amount_usd":       amount,
                            "fee_usd":          compute_fee(amount, is_batch=True),
                            "status":           status,
                            "is_batch":         True,
                            "day_of_week":      batch_date.strftime("%A"),
                        })

            current_date += timedelta(weeks=1)
            week_number  += 1

    return transactions


def generate_transactions(clients_df: pd.DataFrame,
                           users_df: pd.DataFrame) -> pd.DataFrame:
    direct_users = users_df[
        users_df["user_segment"] == "freelancer_direct"
    ].to_dict("records")

    direct_txns = []
    for user in direct_users:
        direct_txns.extend(generate_direct_transactions(user))

    b2b_txns = generate_b2b_transactions(clients_df, users_df)

    b2b_txns_df = pd.DataFrame(b2b_txns) if b2b_txns else pd.DataFrame()
    if not b2b_txns_df.empty:
        b2b_txns_df["transaction_date"] = pd.to_datetime(
            b2b_txns_df["transaction_date"]
        )

    b2b_a_users = users_df[
        (users_df["user_segment"] == "freelancer_b2b") &
        (users_df["_archetype"] == "A")
    ].to_dict("records")

    if not b2b_txns_df.empty:
        completed_b2b = b2b_txns_df[b2b_txns_df["status"] == "completed"]
        completed_dates = set(
            zip(completed_b2b["user_id"],
                completed_b2b["transaction_date"].dt.date)
        )
    else:
        completed_dates = set()

    def _make_onboarding_txn(user, signup_offset_days=0):
        cid = user["b2b_client_id"]
        client_row = clients_df[clients_df["b2b_client_id"] == cid].iloc[0]
        corridor = client_row["primary_corridor"]
        signup = pd.Timestamp(user["signup_date"]).date()
        txn_date = signup + timedelta(days=signup_offset_days)
        if txn_date > END_DATE:
            return None
        amount = draw_amount(user["_personal_amount_mean"], "A")
        return {
            "transaction_id":   str(uuid.uuid4()),
            "user_id":          user["user_id"],
            "b2b_client_id":    cid,
            "transaction_date": txn_date,
            "corridor":         corridor,
            "amount_usd":       amount,
            "fee_usd":          compute_fee(amount, is_batch=True),
            "status":           "completed",
            "is_batch":         True,
            "day_of_week":      txn_date.strftime("%A"),
        }

    onboarding_txns = []
    for user in b2b_a_users:
        uid    = user["user_id"]
        signup = pd.Timestamp(user["signup_date"]).date()

        days_since_monday = signup.weekday()
        iso_week_start = signup - timedelta(days=days_since_monday)

        for week_offset in range(3):
            target_week_start = iso_week_start + timedelta(weeks=week_offset)
            target_week_dates = [
                target_week_start + timedelta(days=i) for i in range(7)
            ]
            has_txn = any((uid, d) in completed_dates for d in target_week_dates)
            if not has_txn:
                txn_date = max(target_week_start, signup)
                offset_days = (txn_date - signup).days
                txn = _make_onboarding_txn(user, signup_offset_days=offset_days)
                if txn:
                    onboarding_txns.append(txn)
                    completed_dates.add((uid, txn_date))

    all_txns = direct_txns + b2b_txns + onboarding_txns
    random.shuffle(all_txns)

    df = pd.DataFrame(all_txns)
    df["transaction_date"] = pd.to_datetime(df["transaction_date"])
    return df


# ── Generate fx_events ─────────────────────────────────────────────────────────

def generate_fx_events(transactions_df: pd.DataFrame) -> pd.DataFrame:
    completed = transactions_df[
        transactions_df["status"] == "completed"
    ].to_dict("records")

    fx_events = []
    for tx in completed:
        fx_events.append(
            compute_fx_event(
                transaction_id=tx["transaction_id"],
                corridor=tx["corridor"],
                amount=tx["amount_usd"],
                tx_date=tx["transaction_date"],
            )
        )

    df = pd.DataFrame(fx_events)
    df["execution_timestamp"] = pd.to_datetime(df["execution_timestamp"])
    return df


# ── Generate credit_signals ────────────────────────────────────────────────────

def generate_credit_signals(users_df: pd.DataFrame,
                             transactions_df: pd.DataFrame) -> pd.DataFrame:
    completed = transactions_df[
        transactions_df["status"] == "completed"
    ].copy()

    completed["week_start"] = (
        completed["transaction_date"]
        .dt.to_period("W")
        .dt.start_time.dt.date
    )

    weekly = (
        completed.groupby(["user_id", "week_start"])
        .agg(
            tx_count_week    =("transaction_id", "count"),
            total_amount_usd =("amount_usd", "sum"),
        )
        .reset_index()
    )

    def avg_gap(group):
        dates = sorted(group["transaction_date"].tolist())
        if len(dates) < 2:
            return None
        gaps = [(dates[i+1] - dates[i]).days for i in range(len(dates)-1)]
        return round(sum(gaps) / len(gaps), 2)

    gaps = (
        completed.groupby(["user_id", "week_start"])
        .apply(avg_gap)
        .reset_index()
        .rename(columns={0: "avg_days_between_tx"})
    )

    weekly = weekly.merge(gaps, on=["user_id", "week_start"], how="left")

    all_weeks = pd.date_range(
        start=START_DATE, end=END_DATE, freq="W-MON"
    ).date.tolist()

    users = users_df["user_id"].tolist()

    grid = pd.DataFrame(
        [(u, w) for u in users for w in all_weeks],
        columns=["user_id", "week_start"]
    )

    full = grid.merge(weekly, on=["user_id", "week_start"], how="left")
    full["tx_count_week"]    = full["tx_count_week"].fillna(0).astype(int)
    full["total_amount_usd"] = full["total_amount_usd"].fillna(0.0)

    user_signups = users_df.set_index("user_id")["signup_date"].to_dict()
    full["signup_date"] = full["user_id"].map(user_signups)
    full = full[full["week_start"] >= full["signup_date"]]
    full = full.drop(columns=["signup_date"])

    full = full.sort_values(["user_id", "week_start"]).reset_index(drop=True)

    missed = []
    current_user = None
    streak = 0

    for _, row in full.iterrows():
        if row["user_id"] != current_user:
            current_user = row["user_id"]
            streak = 0
        if row["tx_count_week"] == 0:
            streak += 1
        else:
            streak = 0
        missed.append(streak)

    full["missed_weeks"] = missed

    full.insert(0, "signal_id", [str(uuid.uuid4()) for _ in range(len(full))])

    return full.reset_index(drop=True)


# ── Validation ─────────────────────────────────────────────────────────────────

def validate(clients_df, users_df, transactions_df, fx_events_df,
             credit_signals_df) -> bool:
    passed = True

    tx_count = len(transactions_df)
    if not (59_500 <= tx_count <= 65_000):
        print(f"❌ Check 1 FAILED: transaction count is {tx_count}. "
              f"Expected 59,500–65,000.")
        passed = False
    else:
        print(f"✅ Check 1 passed: {tx_count:,} transactions generated.")

    merged = transactions_df.merge(fx_events_df, on="transaction_id", how="inner")
    merged["true_net_margin"] = (
        merged["fee_usd"] + merged["net_fx_margin"] - merged["provider_cost"]
    )
    corridor_margin = (
        merged.groupby("corridor_x")["true_net_margin"]
        .mean()
        .rename("avg_true_net_margin")
    )

    trap_corridors    = ["EU→NG", "US→TZ"]
    healthy_corridors = ["US→KE", "EU→ZA"]

    trap_avg    = corridor_margin[trap_corridors].mean()
    healthy_avg = corridor_margin[healthy_corridors].mean()

    if not (trap_avg < healthy_avg * 0.70):
        print(f"❌ Check 2 FAILED: trap corridor margin ({trap_avg:.4f}) is not "
              f"at least 30% below healthy ({healthy_avg:.4f}).")
        passed = False
    else:
        print(f"✅ Check 2 passed: trap corridors avg margin {trap_avg:.4f} vs "
              f"healthy {healthy_avg:.4f}.")

    at_risk_ids = clients_df[
        clients_df["_at_risk"] == True
    ]["b2b_client_id"].tolist()

    silent_count = 0
    for cid in at_risk_ids:
        client_signup = clients_df.loc[
            clients_df["b2b_client_id"] == cid, "signup_date"
        ].values[0]
        week14_date = pd.Timestamp(client_signup) + timedelta(weeks=14)
        post_week14 = transactions_df[
            (transactions_df["b2b_client_id"] == cid) &
            (transactions_df["transaction_date"] > week14_date)
        ]
        if len(post_week14) == 0:
            silent_count += 1

    if not (70 <= silent_count <= 80):
        print(f"❌ Check 3 FAILED: {silent_count} at-risk clients went silent. "
              f"Expected 70–80.")
        passed = False
    else:
        print(f"✅ Check 3 passed: {silent_count} at-risk clients silent after week 14.")

    cs = credit_signals_df.copy()
    cs["week_start"] = pd.to_datetime(cs["week_start"])

    user_signups = users_df.set_index("user_id")["signup_date"].to_dict()
    cs["signup_date"] = pd.to_datetime(cs["user_id"].map(user_signups))
    cs["user_day"] = (cs["week_start"] - cs["signup_date"]).dt.days
    early = cs[cs["user_day"] <= 30]

    credit_ready = 0
    for uid, group in early.groupby("user_id"):
        group = group.sort_values("week_start")
        active_weeks = (group["tx_count_week"] > 0).sum()
        max_missed   = group["missed_weeks"].max()
        rising       = (
            group["total_amount_usd"].iloc[-1] >
            group["total_amount_usd"].iloc[0]
            if len(group) > 1 else False
        )
        if active_weeks >= 3 and max_missed <= 1 and rising:
            credit_ready += 1

    if credit_ready < 200:
        print(f"❌ Check 4 FAILED: only {credit_ready} credit-ready users. "
              f"Expected at least 200.")
        passed = False
    else:
        print(f"✅ Check 4 passed: {credit_ready} credit-ready users detected.")

    valid_user_ids = set(users_df["user_id"])
    valid_tx_ids   = set(transactions_df["transaction_id"])

    orphan_users = set(transactions_df["user_id"]) - valid_user_ids
    orphan_txns  = set(fx_events_df["transaction_id"]) - valid_tx_ids

    if orphan_users:
        print(f"❌ Check 5 FAILED: {len(orphan_users)} orphaned user_ids "
              f"in transactions.")
        passed = False
    elif orphan_txns:
        print(f"❌ Check 5 FAILED: {len(orphan_txns)} orphaned transaction_ids "
              f"in fx_events.")
        passed = False
    else:
        print(f"✅ Check 5 passed: all foreign keys valid.")

    archetype_map = users_df.set_index("user_id")["_archetype"].to_dict()
    cs["archetype"] = cs["user_id"].map(archetype_map)
    archetype_a = cs[cs["archetype"] == "A"]

    early_a = archetype_a[archetype_a["user_day"] <= 30]
    a_users  = early_a.groupby("user_id")["missed_weeks"].mean()
    pct_consistent = (a_users < 1).mean()

    if pct_consistent < 0.90:
        print(f"❌ Reliability Check 1 FAILED: only {pct_consistent:.0%} of "
              f"Archetype A users have avg missed_weeks < 1 in first 30 days.")
        passed = False
    else:
        print(f"✅ Reliability Check 1 passed: {pct_consistent:.0%} of "
              f"Archetype A users are consistent in first 30 days.")

    non_monotonic = 0
    for cid in at_risk_ids:
        client_signup = clients_df.loc[
            clients_df["b2b_client_id"] == cid, "signup_date"
        ].values[0]
        client_txns = transactions_df[
            transactions_df["b2b_client_id"] == cid
        ].copy()
        client_txns["week_number"] = (
            (pd.to_datetime(client_txns["transaction_date"]) -
             pd.Timestamp(client_signup)).dt.days // 7
        )
        weekly_counts = (
            client_txns.groupby("week_number")
            .size()
            .reset_index(name="count")
            .sort_values("week_number")
        )
        decay_window = weekly_counts[weekly_counts["week_number"] >= 8]
        if len(decay_window) > 1:
            counts = decay_window["count"].tolist()
            reversals = sum(
                counts[i] > counts[i-1]
                for i in range(1, len(counts))
            )
            if reversals > 1:
                non_monotonic += 1

    pct_monotonic = 1 - (non_monotonic / max(1, len(at_risk_ids)))
    if pct_monotonic < 1.0:
        print(f"❌ Reliability Check 2 FAILED: {non_monotonic} at-risk clients "
              f"have non-monotonic decay.")
        passed = False
    else:
        print(f"✅ Reliability Check 2 passed: all at-risk client decays "
              f"are monotonic.")

    tx_with_archetype = transactions_df.copy()
    tx_with_archetype["archetype"] = tx_with_archetype["user_id"].map(archetype_map)
    archetype_a_txns = tx_with_archetype[tx_with_archetype["archetype"] == "A"]

    user_cv = (
        archetype_a_txns.groupby("user_id")["amount_usd"]
        .agg(["mean", "std"])
        .dropna()
    )
    user_cv["cv"] = user_cv["std"] / user_cv["mean"]
    pct_tight = (user_cv["cv"] < 0.15).mean()

    if pct_tight < 0.90:
        print(f"❌ Reliability Check 3 FAILED: only {pct_tight:.0%} of "
              f"Archetype A users have amount CV < 0.15.")
        passed = False
    else:
        print(f"✅ Reliability Check 3 passed: {pct_tight:.0%} of "
              f"Archetype A users have tight amount variance.")

    return passed


# ── Main ───────────────────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(description="Generate synthetic Payd data.")
    parser.add_argument("--seed", type=int, default=42,
                        help="Random seed for reproducibility. Default: 42")
    args = parser.parse_args()

    random.seed(args.seed)
    np.random.seed(args.seed)
    Faker.seed(args.seed)

    print(f"\n🚀 Starting generation with seed={args.seed}\n")

    print("Generating b2b_clients...")
    clients_df = generate_b2b_clients()
    print(f"   {len(clients_df):,} clients generated. "
          f"{clients_df['_at_risk'].sum()} marked at-risk.\n")

    print("Generating users...")
    users_df = generate_users(clients_df)
    print(f"   {len(users_df):,} users generated.\n")

    print("Generating transactions (this is the slow step)...")
    transactions_df = generate_transactions(clients_df, users_df)
    print(f"   {len(transactions_df):,} transactions generated.\n")

    print("Generating fx_events...")
    fx_events_df = generate_fx_events(transactions_df)
    print(f"   {len(fx_events_df):,} fx_events generated.\n")

    print("Generating credit_signals...")
    credit_signals_df = generate_credit_signals(users_df, transactions_df)
    print(f"   {len(credit_signals_df):,} credit_signal rows generated.\n")

    print("Running validation checks...\n")
    passed = validate(
        clients_df, users_df, transactions_df, fx_events_df, credit_signals_df
    )

    if not passed:
        print("\n❌ Validation failed. No files written. Fix issues and rerun.\n")
        return

    print("\nWriting output files to data/raw/...\n")

    clients_out = clients_df.drop(columns=["_at_risk"])
    users_out   = users_df.drop(columns=["_archetype", "_personal_amount_mean"])

    clients_out.to_csv("data/raw/b2b_clients.csv",      index=False)
    users_out.to_csv("data/raw/users.csv",               index=False)
    transactions_df.to_csv("data/raw/transactions.csv",  index=False)
    fx_events_df.to_csv("data/raw/fx_events.csv",        index=False)
    credit_signals_df.to_csv("data/raw/credit_signals.csv", index=False)

    print("✅ All files written successfully.\n")
    print("── Summary ──────────────────────────────────────────────────────")
    print(f"  b2b_clients   : {len(clients_out):,} rows")
    print(f"  users         : {len(users_out):,} rows")
    print(f"  transactions  : {len(transactions_df):,} rows")
    print(f"  fx_events     : {len(fx_events_df):,} rows")
    print(f"  credit_signals: {len(credit_signals_df):,} rows")
    print("─────────────────────────────────────────────────────────────────\n")


if __name__ == "__main__":
    main()