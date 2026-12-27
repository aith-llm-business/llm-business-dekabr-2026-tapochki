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
    fig = Figure(figsize=(12, 8.6), facecolor="white")
    FigureCanvasAgg(fig)
    full = fig.add_axes((0.105, 0.54, 0.82, 0.26))
    zoom = fig.add_axes((0.105, 0.153, 0.82, 0.222))
    end = max(load, capacity)
    server_cost = fixed + marginal * capacity
    fig.text(0.055, 0.928, "Месячные расходы на разбор инцидентов", size=22,
             weight="bold", color=ink)
    for ax in [full, zoom]:
        ax.spines[:].set_visible(False)
        ax.tick_params(length=0, pad=8, labelsize=11, colors=muted)
        ax.grid(axis="y", color=grid, linewidth=0.9)
        ax.set_axisbelow(True)
        ax.set_ylabel("USD в месяц", size=12, color=muted, labelpad=10)
        xmax = end if ax is full else max(1, load)
        ax.set_xlim(0, xmax * (1.035 if ax is full else 1.29))
        ax.yaxis.set_major_locator(MaxNLocator(nbins=5, steps=[1, 2, 5, 10]))
        for pos in ((load, capacity) if ax is full else (load,)):
            ax.axvline(pos, color="#8193A0", linewidth=1.2, linestyle=(0, (3, 3)))
        for i, (name, rate) in enumerate(rates.items()):
            color, style = styles[i % len(styles)]
            ax.plot((0, xmax), (0, rate * xmax), color=color, ls=style, lw=2.7,
                    label=f"{name} · API", marker="o", markevery=[1], ms=5)
        ax.plot(0, 0, "o", ms=6, color=ink, clip_on=False, zorder=5)
        ceiling = max(rates.values()) * xmax
        if ax is full:
            ceiling = max(ceiling, server_cost)
        ax.set_ylim(0, 1.13 * ceiling if ceiling else 1)
        digits = 0 if ceiling >= 10 else 1 if ceiling >= 1 else 3
        ax.yaxis.set_major_formatter(FuncFormatter(lambda y, _, d=digits: number(y, d)))
    full.plot((0, capacity), (fixed, server_cost), color=local, lw=2.9,
              marker="o", markevery=[1], ms=7, label="GPT-OSS-20B · свой сервер")
    for ax in (full, zoom):
        ax.xaxis.set_major_locator(MaxNLocator(nbins=7, integer=True))
        ax.xaxis.set_major_formatter(FuncFormatter(lambda v, _: number(v)))
        ax.set_xlabel("Решённые задачи за месяц", labelpad=7, size=11, color=ink)
    last = -1
    for name in sorted(rates, key=rates.get):
        rate = rates[name]
        y = rate * load
        label_y = max(y, last + zoom.get_ylim()[1] * 0.105)
        zoom.annotate(f"{name}   {number(y, 4)}", xy=(load, y),
                      xytext=(1.03 * load, label_y), ha="left", va="center",
                      size=10, color=styles[list(rates).index(name) % len(styles)][0])
        last = label_y
    zoom.set_xticks([x for x in zoom.get_xticks() if 0 <= x < .96 * load] + [load])
    fig.legend(*full.get_legend_handles_labels(), loc="center left",
               bbox_to_anchor=(0.047, 0.886), ncol=4, frameon=False, labelcolor=ink,
               fontsize=11, columnspacing=1.5, handlelength=2.4, handletextpad=0.6)
    for pos, name in [(load, "Пилот"), (capacity, "Предел сервера")]:
        full.text(pos, 1.045, f"{name}  ·  {number(pos)}", color=muted, weight="bold",
                  ha="left" if pos < end else "right", size=11,
                  transform=full.get_xaxis_transform())
    zoom.set_title(f"Расходы на API для пилота  ·  {number(load)} решений в месяц", loc="left",
                   size=13, color=ink, weight="bold", pad=10)
    zoom.set_title(f"Свой сервер  ·  {number(fixed + marginal * load, 2)} USD",
                   loc="right", size=11, color=local, weight="bold", pad=10)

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
