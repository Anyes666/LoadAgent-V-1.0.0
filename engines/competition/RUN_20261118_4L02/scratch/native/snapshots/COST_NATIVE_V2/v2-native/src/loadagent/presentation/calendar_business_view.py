"""Same deterministic V2 ledger beside the 3D view and in the report sidebar."""

from copy import deepcopy
import streamlit as st
from src.loadagent.exports.calendar_reports import (
    BUSINESS_ORDER_HEADERS,
    BUSINESS_VEHICLE_HEADERS,
    BUSINESS_ALLOCATION_HEADERS,
    business_order_rows,
    business_vehicle_rows,
    business_allocation_rows,
)


def render_business_panel(business, *, vehicle_id=None):
    if not business.get("enabled"):
        return
    value = deepcopy(business)
    if vehicle_id:
        value["vehicles"] = [v for v in value.get("vehicles", []) if v["vehicle_id"] == vehicle_id]
        order_ids = {
            (a["actual_destination"], a["order_id"])
            for v in value["vehicles"]
            for a in v.get("allocation_rows", [])
        }
        value["orders"] = [
            r
            for r in value.get("orders", [])
            if (r["actual_destination"], r["order_id"]) in order_ids
        ]
    with st.expander("入库48小时 · 运费减车费3000元门槛", expanded=False):
        st.caption(
            "起点临沂；一票一笔总运费，车费已含司机/油费/高速。仅仿真，金额未知不放行；不等同已收款或现场批准。"
        )
        for title, headers, rows in (
            ("订单与截止", BUSINESS_ORDER_HEADERS, business_order_rows(value)),
            ("逐车经营门禁", BUSINESS_VEHICLE_HEADERS, business_vehicle_rows(value)),
            (
                "拆单分摊（原单总额只计一次）",
                BUSINESS_ALLOCATION_HEADERS,
                business_allocation_rows(value),
            ),
        ):
            st.markdown("**" + title + "**")
            if rows:
                st.dataframe(
                    [dict(zip(headers, r)) for r in rows], hide_index=True, width="stretch"
                )
            else:
                st.caption("当前范围暂无已到场并可归属的记录。")
