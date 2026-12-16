"""Use artificial tickets to explain the limits of the autonomous-truck screens."""

from experiments.linyi_lane_scale.mechanics import DUE, TARGET, Ticket, Vehicle, bill, ticket_price
from experiments.linyi_lane_scale.scale import capacity


def screen():
    """Evaluate the four examples without reading files or choosing a dispatch."""
    volume_mm3 = 1_500_000_000
    mass_g = 1_000_000
    unit_mm = ((1_500, 1_000, 1_000),)
    work_s = 30
    unit_price_fen = ticket_price(volume_mm3, mass_g, (105_000, 1))
    tickets = tuple(
        Ticket(
            j=index, stop="演示点", net=net_fen, g=mass_g, v=volume_mm3,
            area=1_500_000, sec=work_s, paid=0, material=0,
            rawQ=max(volume_mm3, 3_200 * mass_g), rawPrice=unit_price_fen, unit=unit_mm,
        )
        for index, net_fen in enumerate((315_000, 235_000), start=1)
    )
    vehicle = Vehicle(
        length=5_000, width=2_200, height=2_000, mass=2_000_000,
        volume=12_000_000_000, fee=200_000, quantity=1, turn=DUE,
    )

    # Both options serve exactly the same tickets and retain the same freight revenue.
    revenue_fen = sum(ticket.net for ticket in tickets)
    external_fen = bill(sum(ticket.rawPrice for ticket in tickets), 2 * work_s, len(tickets))
    added_operations_fen = 40_000
    own_fen = vehicle.fee + added_operations_fen

    # Separate invoice example. Reprice the same batch after removing one ticket.
    removed_fen, retained_fen = 6_000, 4_000
    floor_before_fen = bill(removed_fen + retained_fen, 2 * work_s, 2)
    floor_after_fen = bill(retained_fen, work_s, 1)

    # The epoch is arbitrary. Time starts at each ticket's own scan completion.
    scan_seconds = (0, 3_600)
    timing = []
    for exit_s in (DUE, DUE + 1):
        slack_s = tuple(scan_s + DUE - exit_s for scan_s in scan_seconds)
        timing.append({
            "exit_s": exit_s,
            "slack_s": slack_s,
            "on_time": min(slack_s) >= 0,
            "penalty_fen": None,
        })

    # Relax the mix by allowing unlimited copies, then bound its best possible net freight.
    ceilings = []
    for capacity_g in (1_000_000, vehicle.mass):
        option = vehicle._replace(mass=capacity_g)
        bound = capacity(tickets, option, widths=(1, 2))
        ceilings.append({
            "capacity_g": capacity_g,
            "gross_margin_ceiling_fen": bound["netCeiling"] - option.fee,
            "excluded_by_ceiling": not bound["capacityA"],
        })

    return {
        "economics": {
            "revenue_fen": revenue_fen,
            "own_truck_fen": vehicle.fee,
            "added_operations_fen": added_operations_fen,
            "gross_margin_fen": revenue_fen - vehicle.fee,
            "external_spend_fen": external_fen,
            "own_spend_fen": own_fen,
            "company_increment_fen": external_fen - own_fen,
        },
        "floor": {
            "removed_list_fen": removed_fen,
            "before_fen": floor_before_fen,
            "after_fen": floor_after_fen,
            "avoided_fen": floor_before_fen - floor_after_fen,
            "empty_fen": bill(0, 0, 0),
        },
        "timing": timing,
        "ceilings": ceilings,
    }


def yuan(fen):
    sign = "-" if fen < 0 else ""
    whole, change = divmod(abs(fen), 100)
    return f"{sign}{whole}.{change:02d} 元"


def main():
    result = screen()
    economics = result["economics"]
    print("自主组车判定演示（人工输入）")
    print(f"单车毛利 {yuan(economics['gross_margin_fen'])}，目标 {yuan(TARGET)}。")
    print(f"同样两票，原购位支出 {yuan(economics['external_spend_fen'])}，"
          f"自运支出 {yuan(economics['own_spend_fen'])}，"
          f"公司增量 {yuan(economics['company_increment_fen'])}。")

    floor = result["floor"]
    print(f"原班保底付款 {yuan(floor['before_fen'])}，撤票后 {yuan(floor['after_fen'])}。"
          f"撤票明细 {yuan(floor['removed_list_fen'])}，重算后仅少付 {yuan(floor['avoided_fen'])}。")
    print(f"若该班清空并取消，演示账单为 {yuan(floor['empty_fen'])}。")

    for time in result["timing"]:
        status = "全部及时" if time["on_time"] else "有票超时"
        first, second = time["slack_s"]
        print(f"第 {time['exit_s']} 秒离场，票 1 余 {first} 秒，票 2 余 {second} 秒，{status}。"
              "罚款未知。")

    for ceiling in result["ceilings"]:
        tonnes = ceiling["capacity_g"] // 1_000_000
        status = "排除达到毛利目标" if ceiling["excluded_by_ceiling"] else "毛利上界未排除，装载等条件待核"
        print(f"限重 {tonnes} 吨，单车毛利上界 {yuan(ceiling['gross_margin_ceiling_fen'])}，{status}。")


if __name__ == "__main__":
    main()
