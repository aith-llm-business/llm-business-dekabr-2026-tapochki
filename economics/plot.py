"""График полной стоимости в пределах мощности одного сервера."""
from math import isfinite

from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure
from matplotlib.ticker import FuncFormatter, MaxNLocator


def number(value, digits=0):
    return f"{value:,.{digits}f}".replace(",", " ").replace(".", ",")


def draw(path, rates, fixed, marginal, capacity, load):
    """rates — USD за решение по API, fixed и marginal — USD/месяц и USD/решение."""
    rates = {name: float(rate) for name, rate in rates.items() if rate is not None}
    fixed, marginal = float(fixed), float(marginal)
    if not rates or capacity <= 0 or load < 0 or any(
        not isfinite(x) or x < 0 for x in [*rates.values(), fixed, marginal]
    ):
        raise ValueError("Проверьте тарифы и нагрузку.")
    ink, muted, grid = "#112A40", "#475D70", "#DFE7EC"
    local = "#A33749"
    styles = [("#1567C2", "-"), ("#07826F", "--"), ("#B46200", "-."), ("#774CAB", ":")]
    fig = Figure(figsize=(12, 8), facecolor="white")
    FigureCanvasAgg(fig)
    full = fig.add_axes((0.095, 0.495, 0.83, 0.297))
    zoom = fig.add_axes((0.095, 0.163, 0.83, 0.227), sharex=full)
    end = max(load, capacity)
    x = (0, end)
    server_cost = fixed + marginal * capacity
    fig.text(0.055, 0.928, "Месячные расходы на разбор инцидентов", size=22,
             weight="bold", color=ink)
    for ax in [full, zoom]:
        ax.spines[:].set_visible(False)
        ax.tick_params(length=0, pad=8, labelsize=11, colors=muted)
        ax.grid(axis="y", color=grid, linewidth=0.9)
        ax.set_axisbelow(True)
        ax.set_ylabel("USD в месяц", size=12, color=muted, labelpad=10)
        ax.set_xlim(0, end * 1.035)
        ax.yaxis.set_major_locator(MaxNLocator(nbins=5, steps=[1, 2, 5, 10]))
        for pos in (load, capacity):
            ax.axvline(pos, color="#8193A0", linewidth=1.2, linestyle=(0, (3, 3)))
        for i, (name, rate) in enumerate(rates.items()):
            color, style = styles[i % len(styles)]
            ax.plot(x, (0, rate * end), color=color, ls=style, lw=2.7,
                    label=f"{name} · API", marker="o", markevery=[1], ms=5)
        ax.plot(0, 0, "o", ms=6, color=ink, clip_on=False, zorder=5)
        ceiling = max(rates.values()) * end
        if ax is full:
            ceiling = max(ceiling, server_cost)
        ax.set_ylim(0, 1.13 * ceiling if ceiling else 1)
        digits = 0 if ceiling >= 10 else 1 if ceiling >= 1 else 3
        ax.yaxis.set_major_formatter(FuncFormatter(lambda y, _, d=digits: number(y, d)))
    full.plot((0, capacity), (fixed, server_cost), color=local, lw=2.9,
              marker="o", markevery=[1], ms=7, label="GPT-OSS-20B · свой сервер")
    if max(rates.values()) * end < fixed * 0.6 and load < end * 0.08:
        # При большом разбросе бюджет пилота на линиях API визуально близок к нулю.
        cheapest = min(rates, key=rates.get)
        pilot = rates[cheapest] * load
        own = fixed + marginal * load
        full.text(0.055, 0.60, "Бюджет пилота за месяц\n"
                  f"{cheapest} по API  ·  {number(pilot, 4)} USD     "
                  f"Свой сервер  ·  {number(own, 2)} USD",
                  transform=full.transAxes, ha="left", va="center",
                  bbox=dict(facecolor="white", edgecolor="none", pad=5),
                  fontsize=12, linespacing=1.6, color=ink)
    fig.legend(*full.get_legend_handles_labels(), loc="center left",
               bbox_to_anchor=(0.047, 0.886), ncol=4, frameon=False, labelcolor=ink,
               fontsize=11, columnspacing=1.5, handlelength=2.4, handletextpad=0.6)
    for pos, name in [(load, "Пилот"), (capacity, "Предел сервера")]:
        full.text(pos, 1.045, f"{name}  ·  {number(pos)}", color=muted, weight="bold",
                  ha="left" if pos < end else "right", size=11,
                  transform=full.get_xaxis_transform())
    title = ("Расходы на API в увеличенном масштабе"
             if max(rates.values()) * end < server_cost else "Сравнение API")
    zoom.set_title(title, loc="left", size=13, color=ink, weight="bold", pad=10)
    zoom.xaxis.set_major_locator(MaxNLocator(nbins=7, integer=True))
    zoom.xaxis.set_major_formatter(FuncFormatter(lambda v, _: number(v)))
    zoom.set_xlabel("Решённые задачи за месяц", labelpad=10, size=12, color=ink)

    crossings = []
    for name, rate in rates.items():
        if rate > marginal:
            count = fixed / (rate - marginal)
            if count <= capacity:
                full.scatter(count, rate * count, s=78, color=local, edgecolor="white", zorder=5)
                crossings.append(f"{name} ≈ {number(count)}")
    note = ("Сервер и API стоят одинаково при такой нагрузке (задач в месяц)\n"
            + "   ·   ".join(crossings) if crossings
            else "При любой нагрузке в пределах мощности сервера все варианты по API дешевле.")
    if len(rates) > 1:
        note = "Линии API пересекаются в нуле. " + note
    fig.text(0.055, 0.026, note, color=muted, size=11)
    fig.savefig(path, dpi=165, metadata={"Software": "Matplotlib"})
