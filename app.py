import hashlib
import os
import pandas as pd
import plotly.express as px
import psycopg2
import streamlit as st

st.set_page_config(page_title="Talentra | LinkedIn & Admin Hub", layout="wide")

DEFAULT_LOCAL_DB_URL = "postgresql://postgres:PASSWORD@localhost:5433/postgres"


def get_db_url() -> str:
    try:
        if "DATABASE_URL" in st.secrets and st.secrets["DATABASE_URL"]:
            return st.secrets["DATABASE_URL"]
    except Exception:
        pass
    return os.getenv("DATABASE_URL", DEFAULT_LOCAL_DB_URL)


@st.cache_resource
def get_connection():
    conn = psycopg2.connect(get_db_url())
    conn.autocommit = False
    return conn


def run_query(sql: str, params: tuple = ()) -> pd.DataFrame:
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(sql, params)
            if cur.description:
                cols = [desc[0] for desc in cur.description]
                return pd.DataFrame(cur.fetchall(), columns=cols)
        return pd.DataFrame()
    except Exception:
        conn.rollback()
        raise


def execute_write(sql: str, params: tuple = ()):
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(sql, params)
        conn.commit()
    except Exception:
        conn.rollback()
        raise


def write_audit(actor_id, action_code: str, entity_name: str, entity_id: str, details: str):
    execute_write(
        """
        INSERT INTO audit_log (actor_user_id, action_code, entity_name, entity_id, details_json)
        VALUES (%s, %s, %s, %s, jsonb_build_object('note', %s::text))
        """,
        (actor_id, action_code, entity_name, str(entity_id), details),
    )


def ensure_demo_seed():
    """Creates sample users, orgs, jobs, and profiles if tables are still empty."""
    users_df = run_query("SELECT id, email, full_name FROM app_user ORDER BY id")
    if not users_df.empty:
        return

    roles = {
        r["code"]: r["id"]
        for _, r in run_query("SELECT id, code FROM app_role").iterrows()
    }
    pw_hash = hashlib.sha256(b"demo-password").hexdigest()

    execute_write(
        """
        INSERT INTO app_user (email, full_name, password_hash, primary_role_id, headline, open_to_work)
        VALUES
            ('admin@talentra.io', 'Aarav Menon (Admin)', %s, %s, 'Platform Operations & Governance', FALSE),
            ('candidate1@talentra.io', 'Priya Nair', %s, %s, 'Senior Backend & PostgreSQL Engineer | Open to Work', TRUE),
            ('recruiter1@talentra.io', 'Rohan Kulkarni', %s, %s, 'Technical Talent Partner @ Northbridge', FALSE),
            ('gigworker1@talentra.io', 'Kavya Sharma', %s, %s, 'Freelance Data & Analytics Specialist', TRUE)
        ON CONFLICT (email) DO NOTHING
        """,
        (
            pw_hash, roles.get("ADMIN"),
            pw_hash, roles.get("CANDIDATE"),
            pw_hash, roles.get("RECRUITER"),
            pw_hash, roles.get("CONSULTANT"),
        ),
    )

    u_map = {
        r["email"]: r["id"]
        for _, r in run_query("SELECT id, email FROM app_user").iterrows()
    }

    execute_write(
        """
        INSERT INTO organisation (legal_name, tax_identifier, tax_country_code, verification_status, created_by)
        SELECT 'Northbridge Workforce Systems', '29AABCN1234F1Z5', 'IN', 'VERIFIED', %s
        WHERE NOT EXISTS (SELECT 1 FROM organisation WHERE legal_name = 'Northbridge Workforce Systems')
        """,
        (u_map.get("admin@talentra.io"),),
    )
    org_id = run_query("SELECT id FROM organisation LIMIT 1")["id"].iloc[0]

    execute_write(
        """
        INSERT INTO candidate_profile (user_id, summary_text, experience_years, expected_salary, expected_salary_currency, profile_completion_pct)
        VALUES (%s, '5+ years building high-throughput relational backends and analytics pipelines.', 5.5, 1800000, 'INR', 92.0)
        ON CONFLICT (user_id) DO NOTHING
        """,
        (u_map.get("candidate1@talentra.io"),),
    )

    skills = run_query("SELECT id FROM skill ORDER BY id")
    cp_id = run_query(
        "SELECT id FROM candidate_profile WHERE user_id = %s",
        (u_map.get("candidate1@talentra.io"),),
    )["id"].iloc[0]
    for _, sk in skills.head(3).iterrows():
        execute_write(
            """
            INSERT INTO candidate_skill (candidate_profile_id, skill_id, years_used)
            VALUES (%s, %s, 4.0)
            ON CONFLICT (candidate_profile_id, skill_id) DO NOTHING
            """,
            (int(cp_id), int(sk["id"])),
        )

    execute_write(
        """
        INSERT INTO job_requirement (organisation_id, posted_by_user_id, title, job_category, location_text, min_salary, max_salary, salary_currency, open_to_consultants, status)
        SELECT %s, %s, 'Lead PostgreSQL & Data Platform Engineer', 'PROFESSIONAL_STAFFING', 'Bengaluru / Hybrid', 1600000, 2400000, 'INR', TRUE, 'OPEN'
        WHERE NOT EXISTS (SELECT 1 FROM job_requirement WHERE title = 'Lead PostgreSQL & Data Platform Engineer')
        """,
        (int(org_id), int(u_map.get("recruiter1@talentra.io"))),
    )

    execute_write(
        """
        INSERT INTO community_post (author_user_id, post_type, content_body)
        SELECT %s, 'HIRING_POST', 'We are scaling our engineering & analytics demand platform—open to referrals and database specialists!'
        WHERE NOT EXISTS (SELECT 1 FROM community_post)
        """,
        (int(u_map.get("recruiter1@talentra.io")),),
    )


# ============================================================================
# SIDEBAR NAVIGATION & ACTIVE USER CONTEXT
# ============================================================================
st.sidebar.title("Talentra Platform")
st.sidebar.caption("Localhost: `localhost:5433/postgres`")

try:
    ensure_demo_seed()
except Exception as exc:
    st.error(f"Database connection error: {exc}")
    st.info("Ensure Talentra PostgreSQL 19 is running on port 5433 and `schema.sql` has been executed.")
    st.stop()

users_df = run_query(
    "SELECT id, full_name, email, headline, open_to_work FROM app_user WHERE deleted_at IS NULL ORDER BY id"
)
selected_user_label = st.sidebar.selectbox(
    "Active Account",
    options=[f"{r['full_name']} ({r['email']})" for _, r in users_df.iterrows()],
)
active_user = users_df.iloc[
    [f"{r['full_name']} ({r['email']})" for _, r in users_df.iterrows()].index(selected_user_label)
]
active_user_id = int(active_user["id"])

ui_mode = st.sidebar.radio(
    "Workspace Mode",
    options=["LinkedIn User & Job Search UI", "Admin & Governance UI"],
)

# ============================================================================
# WORKSPACE 1: LINKEDIN-STYLE USER & JOB SEARCH UI
# ============================================================================
if ui_mode == "LinkedIn User & Job Search UI":
    st.title("Talentra Network & Job Search")
    st.caption("Connect with professionals, endorse skills, share updates, search roles, and track applications.")

    tab_feed, tab_jobs, tab_network = st.tabs(
        ["Feed & Endorsements", "Job Search & Tracker", "My Profile & Connections"]
    )

    with tab_feed:
        left_col, right_col = st.columns([2, 1])

        with left_col:
            st.subheader("Create a Post")
            with st.form("new_post_form", clear_on_submit=True):
                post_type = st.selectbox("Post Type", ["UPDATE", "JOB_TIP", "HIRING_POST"])
                post_body = st.text_area("What would you like to share with your network?", height=90)
                if st.form_submit_button("Publish Post"):
                    if post_body.strip():
                        execute_write(
                            "INSERT INTO community_post (author_user_id, post_type, content_body) VALUES (%s, %s, %s)",
                            (active_user_id, post_type, post_body.strip()),
                        )
                        write_audit(active_user_id, "CREATE_POST", "community_post", "new", post_type)
                        st.success("Post published!")
                        st.rerun()

            st.subheader("Network Feed")
            posts_df = run_query(
                """
                SELECT cp.id, u.full_name, u.headline, cp.post_type, cp.content_body, cp.created_at
                FROM community_post cp
                JOIN app_user u ON u.id = cp.author_user_id
                WHERE cp.deleted_at IS NULL
                ORDER BY cp.created_at DESC
                LIMIT 20
                """
            )
            for _, p in posts_df.iterrows():
                with st.container(border=True):
                    st.markdown(f"**{p['full_name']}** · *{p['post_type']}*")
                    st.caption(f"{p['headline'] or ''} · {str(p['created_at'])[:19]}")
                    st.write(p["content_body"])

                    comments_df = run_query(
                        """
                        SELECT u.full_name, cc.comment_body, cc.created_at
                        FROM community_comment cc
                        JOIN app_user u ON u.id = cc.author_user_id
                        WHERE cc.community_post_id = %s
                        ORDER BY cc.created_at ASC
                        """,
                        (int(p["id"]),),
                    )
                    for _, c in comments_df.iterrows():
                        st.markdown(f"↳ **{c['full_name']}:** {c['comment_body']}")

                    with st.form(f"comment_form_{p['id']}", clear_on_submit=True):
                        c_text = st.text_input("Add a comment", key=f"c_input_{p['id']}")
                        if st.form_submit_button("Comment"):
                            if c_text.strip():
                                execute_write(
                                    """
                                    INSERT INTO community_comment (community_post_id, author_user_id, comment_body)
                                    VALUES (%s, %s, %s)
                                    """,
                                    (int(p["id"]), active_user_id, c_text.strip()),
                                )
                                st.rerun()

        with right_col:
            st.subheader("Skill Endorsements")
            endorseable_df = run_query(
                """
                SELECT
                    cs.id AS candidate_skill_id,
                    u.full_name AS candidate_name,
                    s.display_name AS skill_name,
                    COUNT(cse.id) AS endorsement_count
                FROM candidate_skill cs
                JOIN candidate_profile cand ON cand.id = cs.candidate_profile_id
                JOIN app_user u ON u.id = cand.user_id
                JOIN skill s ON s.id = cs.skill_id
                LEFT JOIN candidate_skill_endorsement cse ON cse.candidate_skill_id = cs.id
                GROUP BY cs.id, u.full_name, s.display_name
                ORDER BY endorsement_count DESC, u.full_name
                """
            )
            for _, row in endorseable_df.iterrows():
                c_a, c_b = st.columns([3, 1])
                c_a.markdown(f"**{row['candidate_name']}** — {row['skill_name']} (`{row['endorsement_count']}`)")
                if c_b.button("Endorse", key=f"end_{row['candidate_skill_id']}"):
                    execute_write(
                        """
                        INSERT INTO candidate_skill_endorsement (candidate_skill_id, endorser_user_id)
                        VALUES (%s, %s)
                        ON CONFLICT DO NOTHING
                        """,
                        (int(row["candidate_skill_id"]), active_user_id),
                    )
                    st.rerun()

    with tab_jobs:
        st.subheader("Search Open Roles")
        f1, f2, f3 = st.columns([2, 2, 1])
        keyword = f1.text_input("Role or keyword", placeholder="e.g., PostgreSQL, Engineer")
        loc_filter = f2.text_input("Location", placeholder="e.g., Bengaluru, Remote")
        cat_filter = f3.selectbox(
            "Category",
            [
                "ALL",
                "PROFESSIONAL_STAFFING",
                "GENERAL_STAFFING",
                "PERMANENT",
                "APPRENTICE",
                "CAMPUS",
                "CONSULTANT_MARKETPLACE",
                "MANAGED_REMOTE",
            ],
        )

        sql_jobs = """
            SELECT
                jr.id,
                jr.title,
                o.legal_name AS company_name,
                jr.job_category,
                jr.location_text,
                jr.min_salary,
                jr.max_salary,
                jr.salary_currency,
                jr.open_to_consultants
            FROM job_requirement jr
            JOIN organisation o ON o.id = jr.organisation_id
            WHERE jr.status = 'OPEN'
              AND jr.deleted_at IS NULL
              AND NOT EXISTS (
                  SELECT 1 FROM block_list bl
                  WHERE bl.blocker_user_id = %s AND bl.blocked_user_id = jr.posted_by_user_id
              )
        """
        params = [active_user_id]
        if keyword.strip():
            sql_jobs += " AND LOWER(jr.title) LIKE LOWER(%s)"
            params.append(f"%{keyword.strip()}%")
        if loc_filter.strip():
            sql_jobs += " AND LOWER(jr.location_text) LIKE LOWER(%s)"
            params.append(f"%{loc_filter.strip()}%")
        if cat_filter != "ALL":
            sql_jobs += " AND jr.job_category = %s"
            params.append(cat_filter)
        sql_jobs += " ORDER BY jr.created_at DESC"

        jobs_df = run_query(sql_jobs, tuple(params))
        if keyword.strip() or loc_filter.strip() or cat_filter != "ALL":
            execute_write(
                """
                INSERT INTO job_search_history (user_id, keyword_query, location_filter, category_filter, results_count)
                VALUES (%s, %s, %s, %s, %s)
                """,
                (active_user_id, keyword.strip() or None, loc_filter.strip() or None, cat_filter, len(jobs_df)),
            )

        cp_row = run_query("SELECT id FROM candidate_profile WHERE user_id = %s", (active_user_id,))
        candidate_profile_id = int(cp_row["id"].iloc[0]) if not cp_row.empty else None

        for _, job in jobs_df.iterrows():
            with st.container(border=True):
                j1, j2, j3 = st.columns([4, 2, 2])
                j1.markdown(f"### {job['title']}")
                j1.write(f"**{job['company_name']}** · {job['location_text']} · `{job['job_category']}`")
                j2.metric(
                    "Compensation",
                    f"{job['salary_currency']} {int(job['min_salary'] or 0):,} - {int(job['max_salary'] or 0):,}",
                )
                if j3.button("Save Job", key=f"save_job_{job['id']}"):
                    execute_write(
                        """
                        INSERT INTO saved_job (user_id, job_requirement_id)
                        VALUES (%s, %s) ON CONFLICT DO NOTHING
                        """,
                        (active_user_id, int(job["id"])),
                    )
                    st.toast("Saved to your jobs!")

                if candidate_profile_id and j3.button("Quick Apply", key=f"apply_job_{job['id']}"):
                    execute_write(
                        """
                        INSERT INTO job_application (job_requirement_id, candidate_profile_id, pipeline_stage)
                        VALUES (%s, %s, 'APPLIED') ON CONFLICT DO NOTHING
                        """,
                        (int(job["id"]), candidate_profile_id),
                    )
                    st.success(f"Applied to {job['title']}!")

        st.divider()
        st.subheader("Saved Jobs & Application Status")
        s_col, a_col = st.columns(2)
        with s_col:
            st.markdown("**Saved Jobs**")
            saved_df = run_query(
                """
                SELECT jr.title, o.legal_name AS company, jr.location_text, sj.saved_at
                FROM saved_job sj
                JOIN job_requirement jr ON jr.id = sj.job_requirement_id
                JOIN organisation o ON o.id = jr.organisation_id
                WHERE sj.user_id = %s
                ORDER BY sj.saved_at DESC
                """,
                (active_user_id,),
            )
            st.dataframe(saved_df, use_container_width=True)

        with a_col:
            st.markdown("**My Applications**")
            apps_df = run_query(
                """
                SELECT jr.title, o.legal_name AS company, ja.pipeline_stage, ja.applied_at
                FROM job_application ja
                JOIN candidate_profile cp ON cp.id = ja.candidate_profile_id
                JOIN job_requirement jr ON jr.id = ja.job_requirement_id
                JOIN organisation o ON o.id = jr.organisation_id
                WHERE cp.user_id = %s
                ORDER BY ja.applied_at DESC
                """,
                (active_user_id,),
            )
            st.dataframe(apps_df, use_container_width=True)

    with tab_network:
        p_col, n_col = st.columns(2)
        with p_col:
            st.subheader("Profile & Open-to-Work Status")
            with st.form("profile_form"):
                new_headline = st.text_input("Headline", value=active_user["headline"] or "")
                otw = st.checkbox("Open to Work / Opportunities", value=bool(active_user["open_to_work"]))
                if st.form_submit_button("Update Profile"):
                    execute_write(
                        "UPDATE app_user SET headline = %s, open_to_work = %s, updated_at = NOW() WHERE id = %s",
                        (new_headline, otw, active_user_id),
                    )
                    st.success("Profile updated.")
                    st.rerun()

        with n_col:
            st.subheader("Grow Your Connections")
            other_users = users_df[users_df["id"] != active_user_id]
            target_label = st.selectbox(
                "Select member",
                options=[f"{r['full_name']} ({r['headline'] or r['email']})" for _, r in other_users.iterrows()],
            )
            rel_type = st.selectbox("Relationship", ["CONNECT", "FOLLOW"])
            if st.button("Send Request / Follow"):
                target_id = int(
                    other_users.iloc[
                        [f"{r['full_name']} ({r['headline'] or r['email']})" for _, r in other_users.iterrows()].index(target_label)
                    ]["id"]
                )
                execute_write(
                    """
                    INSERT INTO user_connection (requester_user_id, addressee_user_id, relation_type, status)
                    VALUES (%s, %s, %s, 'ACCEPTED')
                    ON CONFLICT DO NOTHING
                    """,
                    (active_user_id, target_id, rel_type),
                )
                st.success("Connection updated!")

            conn_df = run_query(
                """
                SELECT u.full_name, u.headline, uc.relation_type, uc.status
                FROM user_connection uc
                JOIN app_user u ON u.id = uc.addressee_user_id
                WHERE uc.requester_user_id = %s
                """,
                (active_user_id,),
            )
            st.dataframe(conn_df, use_container_width=True)

# ============================================================================
# WORKSPACE 2: ADMIN & GOVERNANCE UI
# ============================================================================
else:
    st.title("Talentra Admin & Governance Console")
    st.caption("Pipeline telemetry, append-only wallet ledger, gig assignments, and immutable audit trail.")

    total_users = int(run_query("SELECT COUNT(*) AS c FROM app_user WHERE deleted_at IS NULL")["c"].iloc[0])
    open_jobs = int(run_query("SELECT COUNT(*) AS c FROM job_requirement WHERE status = 'OPEN' AND deleted_at IS NULL")["c"].iloc[0])
    total_apps = int(run_query("SELECT COUNT(*) AS c FROM job_application")["c"].iloc[0])
    wallet_df = run_query(
        "SELECT COALESCE(SUM(amount), 0) AS s FROM wallet_ledger WHERE currency_code = 'INR'"
    )
    wallet_volume = float(wallet_df["s"].iloc[0]) if not wallet_df.empty else 0.0

    k1, k2, k3, k4 = st.columns(4)
    k1.metric("Total Users", total_users)
    k2.metric("Open Job Requirements", open_jobs)
    k3.metric("Total Applications", total_apps)
    k4.metric("Wallet Ledger Volume (INR)", f"{wallet_volume:,.0f}")

    c_left, c_right = st.columns(2)
    with c_left:
        st.subheader("Applications by Pipeline Stage")
        stage_df = run_query("SELECT pipeline_stage, COUNT(*) AS count FROM job_application GROUP BY pipeline_stage")
        if not stage_df.empty:
            st.plotly_chart(px.bar(stage_df, x="pipeline_stage", y="count", color="pipeline_stage"), use_container_width=True)
        else:
            st.info("No application records yet.")

    with c_right:
        st.subheader("Job Postings by Category")
        cat_df = run_query("SELECT job_category, COUNT(*) AS jobs FROM job_requirement GROUP BY job_category")
        if not cat_df.empty:
            st.plotly_chart(px.pie(cat_df, names="job_category", values="jobs"), use_container_width=True)
        else:
            st.info("No job requirements yet.")

    st.divider()
    w_col, a_col = st.columns(2)

    with w_col:
        st.subheader("Append-Only Wallet Ledger")
        with st.form("wallet_entry_form", clear_on_submit=True):
            target_u = st.selectbox(
                "Account",
                options=[f"{r['full_name']} ({r['email']})" for _, r in users_df.iterrows()],
                key="wallet_user_select",
            )
            entry_type = st.selectbox("Entry Type", ["RECHARGE", "JOB_POST_DEBIT", "DOWNLOAD_DEBIT", "OUTREACH_DEBIT", "REFUND"])
            amount = st.number_input("Amount (INR)", step=100.0, value=500.0)
            note = st.text_input("Reference / Note", value="Credit adjustment")
            if st.form_submit_button("Post Ledger Entry"):
                u_id = int(
                    users_df.iloc[
                        [f"{r['full_name']} ({r['email']})" for _, r in users_df.iterrows()].index(target_u)
                    ]["id"]
                )
                execute_write(
                    """
                    INSERT INTO wallet_ledger (user_id, entry_type, amount, currency_code, reference_note)
                    VALUES (%s, %s, %s, 'INR', %s)
                    """,
                    (u_id, entry_type, amount, note),
                )
                write_audit(active_user_id, "WALLET_LEDGER_ENTRY", "wallet_ledger", u_id, f"{entry_type}: {amount}")
                st.success("Ledger entry appended.")
                st.rerun()

        ledger_df = run_query(
            """
            SELECT u.full_name, wl.entry_type, wl.amount, wl.currency_code, wl.reference_note, wl.created_at
            FROM wallet_ledger wl
            JOIN app_user u ON u.id = wl.user_id
            ORDER BY wl.created_at DESC
            LIMIT 25
            """
        )
        st.dataframe(ledger_df, use_container_width=True)

    with a_col:
        st.subheader("Immutable Audit Log")
        audit_df = run_query(
            """
            SELECT
                al.id,
                COALESCE(u.full_name, 'System') AS actor,
                al.action_code,
                al.entity_name,
                al.entity_id,
                al.details_json::text AS details,
                al.created_at
            FROM audit_log al
            LEFT JOIN app_user u ON u.id = al.actor_user_id
            ORDER BY al.created_at DESC
            LIMIT 30
            """
        )
        st.dataframe(audit_df, use_container_width=True)
        
