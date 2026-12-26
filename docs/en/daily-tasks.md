# Daily Tasks

Back: [Documentation home](index.md) / [README](https://github.com/AliceJump/ok-end-field/blob/master/README.md)

## Overview

The Daily Tasks card no longer uses a "config selection" dropdown just to hide parameters. Task choices are shown directly in fixed execution groups. A list item means that task participates in this daily run; the program owns the order so users cannot split shared-state groups or the combat block.

Subtask parameters still live on each subtask's own card and can be overridden per account from Account Configuration. Daily stamina farming and daily auto delivery continue to use the dedicated "Daily Stamina Farming" and "Daily Auto Delivery" cards; the latter exposes target ticket amount, region, and arrival method.

If ESC is pressed repeatedly, raise "Settings / Delay after main-screen single action" (1.5 or higher recommended).

### Subtasks and run order

The fixed order is defined in `build_task_plan()` in [DailyTask.py](../../src/tasks/onetime/DailyTask.py):

```mermaid
flowchart TD
    A[Start daily tasks] --> B[Dijiang block\nGift → Organize → Harvest]
    B --> C[Other dailies\nMail → Handover → Region Building → Craft → Credit → Credit Shop]
    C --> D[Combat block\nStamina Farming → Computation]
    D --> E[Rewards\nEvent Rewards → Daily Rewards]
    E --> F{Auto Delivery enabled?}
    F -->|No| H[Final reset]
    F -->|Yes| G[Auto Delivery]
    G -->|Success| H
    G -->|Failure/exception| X[Stop remaining tasks and close the game]
    H --> I[End]
```

Default selections:
- Dijiang tasks: Gift Giving, Dijiang Organize, Dijiang Harvest.
- Other tasks: Collect Mail, Handover Delivery Commissions, Region Building, Craft Equipment, Collect Credit, Buy Credit Shop.
- Combat tasks: Stamina Farming, Computation.
- Reward tasks: Event Rewards, Daily Rewards.
- Auto Delivery: disabled by default.
- Final reset: Teleport to the right-side Dijiang transfer point.

Consecutive Dijiang tasks reuse the confirmed Dijiang state. The combat tasks always stay together. Rewards are pinned after the normal business tasks.

Auto Delivery is isolated as a high-risk long-running task after rewards and immediately before the final reset. It only counts as successful after delivery submission is confirmed. If any critical step returns failure or raises, Daily Tasks stops immediately, skips the final reset and any remaining end-of-run command, and closes the game instead of attempting a protocol teleport while carrying cargo.

> External commands run at the end by default. If Auto Delivery causes a fatal stop, an end-of-run external command is skipped. Set "External command timing" to the beginning if it must run first.

### Execution flow

```mermaid
flowchart TD
    A[Start daily tasks] --> B{Multi-account mode}
    B -->|Off| C[Use current account]
    B -->|On| D[Read account list]
    D --> E[Switch account and log in]
    C --> F[Build build_task_plan]
    E --> F
    F --> G{External command timing}
    G -->|Very start| H[Run external command]
    G -->|Very end| I[Run subtasks one by one]
    H --> I
    I --> J[Claim daily rewards and teleport]
    J --> K{External command at the end}
    K -->|Yes| L[Run external command]
    K -->|No| M[Generate and open temporary summary]
    L --> M
    M --> N[End]
```

> Multi-account mode (all accounts must have been logged in before in-game, and any one account must remain logged in)

 1. First try switching to the first account
 2. Run dailies after switching
 3. After dailies, try switching to the second account
 4. Loop until there are no accounts left to switch to

## Subtask introduction

### Gift giving

> Checklist: 「Dijiang/Cambridge」 can be teleported to, 「Operator Contact Station」 is available, enable 「Buy materials」 in 『⭐Region Building』, and enable 『Whether to buy gifts』 to ensure gifts are sufficient.

Improve operator favorability via 「Dijiang / Operator Contact Station / Give Gift」. If an operator is encountered on the way, interact directly to finish the gift.

The character teleports to 「Dijiang/Cambridge」, walks to the 「Operator Contact Station」, and finally interacts to complete the gift.

Options: 『⭐Gift giving』『Max gift attempts』『Gifts per time』『Preferred gift target』. Defaults: on, `2`, `2`, and the first item of the character list respectively.

### Dijiang one-click store

> Checklist: the 「Dijiang」 area is reachable and the backpack can be opened normally. **Make sure that usable items such as healing potions are not mistakenly stored before enabling.**

Whether to open the backpack on Dijiang and click 「One-click Store」. The task teleports to Dijiang, presses B to open the backpack, and clicks after OCR-recognizing the 「Store」 button.

> Note: it only directly clicks 「One-click Store」; please confirm the one-click store options do not include usable items before enabling.

Options: 『⭐Dijiang one-click store』

### Collect mail

> Checklist: the 「Mailbox」 is available.

Whether to go to the 「Mailbox」 and claim mail.

Options: 『⭐Collect mail』

### Outpost exchange

> Checklist: 「Region Building / Outpost Management」 is available and at least one outpost can trade. Enable 「Buy materials」 in 『⭐Region Building』 to prevent dispatch tickets from overflowing.

Obtain dispatch tickets through trading in 「Region Building / Outpost Management」.

The program traverses all outposts in all regions to obtain as many dispatch tickets as possible. **The goods the program supports trading** are listed in `goods_dict` in [world_map.json](../../assets/data/world_map.json).

Newly supported goods: [Amethyst Bottle](../../assets/data/world_map.json#L28) and [Amethyst Part](../../assets/data/world_map.json#L29) in Valley 4, plus [Xiranite](../../assets/data/world_map.json#L46), [Cuprium Part](../../assets/data/world_map.json#L47), and [Separator Core](../../assets/data/world_map.json#L48) in Wuling.

Options: 『⭐Outpost exchange』『Trading goods priority sequence』『Outpost exchange only buys priority goods』

When 『Outpost exchange only buys priority goods』 is enabled, only goods in the 「Trading goods priority sequence」 are exchanged when that sequence is non-empty; when the sequence is empty, the original logic is used.

#### Trading goods priority sequence

The 『Trading goods priority sequence』 option is empty by default, in which case the program recognizes *goods the outpost accepts* and trades the *program-supported goods* among them in **random order**.

To make the program trade in order, fill the 『Trading goods priority sequence』 with **goods names or regular expressions separated by commas `,`**, so that:

- For **priority goods** that are both *accepted by the outpost* and *supported by the program*, they are traded in **fill order**.
- Other goods are traded in random order after the priority goods.
- Wrong / not accepted / not supported goods names are ignored.

Complete goods names supported by the current outpost use exact matching; other entries use regular-expression search within goods names. Use names in the game's current language. For example, `Xiranite` matches only Xiranite, not Heavy Xiranite or other goods containing “Xiranite”; use `.*Xiranite.*` to match all goods containing “Xiranite”. In Chinese, the equivalent entries are `息壤` and `.*息壤.*`, with `重息壤` being a separate good.

#### Example

Game version 1.1: Valley 4's `20 Crystal Shell + 24 Citrus Canned + 18 Selected Buckwheat Cure Capsule + 18 High-capacity Valley Battery` is the full-output mineral line; Wuling's `6 High-quality Needle Injection + 12 Mid-capacity Wuling Battery` is the version's full-output line.

You can fill the 『Trading goods priority sequence』 with `晶体外壳,\b柑实罐头,精选荞愈,高容谷地,优质芽针,中容武陵` to save batteries in Valley 4 (moving power reduces Wuling battery consumption) and consume medicines first in Wuling (preventing medicine overflow from blocking the battery line).

### Handover delivery commissions

> Checklist: 「Region Building / Warehouse Node / Delivery Commission List」 and 「Commissions I handed over」 are available.

Whether to claim the 「Commissions I handed over」 reward once in 「Region Building / Warehouse Node」 and hand over all delivery commissions. The program claims the reward on the first entry into any region's 「Warehouse Node」, then traverses all regions to hand over all commissions.

There may be cases of unclaimed commissions / damaged goods, so maximum profit cannot be guaranteed.

Options: 『⭐Handover delivery commissions』. Reward claiming is enabled by default.

### Simple crafting

> Checklist: 「Simple Crafting interface has craftable items」.

Whether to go to the 「Simple Crafting」 interface and craft items.

Options: 『⭐Simple crafting』

### Craft equipment

> Checklist: 「Equipment Crafting / Set Equipment Crafting」 is available. Daily equipment originals production is no less than 50.

Whether to go to 「Equipment Crafting / Set Equipment Crafting」 and craft one **first-item-in-list** piece of equipment. Make sure you have enough **equipment originals** and dispatch tickets.

Options: 『⭐Craft equipment』

### Collect credit

> Checklist: the 「Dijiang」 area is reachable. Own at least 25 friends. 「Procurement Center / Credit Exchange」 is available.

Whether to visit a friend's 「Dijiang」 and boost at the 「Visitor Terminal」 to earn credit. After boosting, go to 「Procurement Center / Credit Exchange」 to collect all boosts.

If the option 『Try only training bay』 is enabled, it first tries to boost only the friend's 「Training Bay」 on Dijiang. If not possible, it boosts another bay at least once.

Options: 『⭐Collect credit』『Try only training bay』

### Dijiang harvest

> Checklist: the 「Dijiang」 area is reachable.

Whether to run the master switch for the subtasks **Collect clues**, **Manufacturing bay**.

Options: 『⭐Dijiang harvest』

#### Collect clues

> Checklist: the 「Dijiang/Reception Room」 area is reachable.

Whether to go to 「Dijiang/Reception Room」 and collect all clues. Once all clues are collected, start intelligence exchange.

To increase the intelligence exchange frequency (more credit to exchange for gacha resources), adding more friends is recommended.

Options: 「Collect clues」 in 『⭐Dijiang harvest』

#### Manufacturing bay

> Checklist: all 「Dijiang/Manufacturing Bay」 areas are reachable. Each area has a crafted item set. Each area has at least one assigned character.

Whether to go to 「Dijiang/Manufacturing Bay」 and collect training materials. The to-be-crafted quantity is topped up after collecting.

To improve manufacturing efficiency, assign characters with suitable talents.

Options: 「Manufacturing bay」 in 『⭐Dijiang harvest』

#### Training bay

Whether to go to 「Dijiang/Training Bay」, collect training materials, and start training again.

Options: 「Training bay」 in 『⭐Dijiang harvest』

### Buy credit shop

> Checklist: 「Procurement Center / Credit Exchange」 is available.

The standalone credit shop task and daily routine use the same settings. Draw priority is off by default. When both tasks are selected, the daily routine collects credits before shopping.

Enable **Prioritize draw items** (`抽卡道具优先`) to buy Arsenal Tickets and Oroberyl first. Until all four refreshes are complete, the task only collects other goods if the purchase dialog confirms twice that they are free. At 620 credits, even a 1-credit purchase would rule out the last refresh. Use the explanation button in the shop settings to see why.

Each refresh must leave 420 credits for one draw item on the next page. The task uses the actual price in the purchase dialog when buying an item.

| Refresh | Fee | Minimum before refresh |
| ---: | ---: | ---: |
| 1 | 80 | 500 |
| 2 | 120 | 540 |
| 3 | 160 | 580 |
| 4 | 200 | 620 |

**After the fourth successful refresh and all detected draw purchases**, the task automatically spends only the excess above 300 on ordinary goods, checking steep discounts first. For example, with 350 credits it can spend up to 50. Each purchase must leave at least 300 for tomorrow. This limit only applies to ordinary goods. If the task stops early, a draw item is unaffordable or the refresh cannot be verified, the task notifies you and skips paid ordinary goods.

With draw priority off, the original strategy buys draw items and highly discounted goods, checks the configured reserve after purchasing and estimates refresh costs at `80/120/160/201`. It refreshes if the estimated remaining balance exceeds 210 and may spend credits on other goods at the end.

### Buy/sell

> Checklist: the 「Dijiang」 area is reachable. Own at least 25 friends. 「Region Building / Material Dispatch / Flexible Demand Materials」 is available. Enable 「Outpost Exchange」 in 『⭐Region Building』 to ensure enough dispatch tickets, and 「Buy materials」 to prevent overflow.

Whether to trade with friends in 「Flexible Demand Materials」 to earn dispatch tickets. It automatically fetches goods info, then decides whether to trade using the price upper/lower bounds. (Unless the purchasable quantity is about to overflow, in which case it always trades.)

In buy-only mode, only buying is performed, not selling. It does not fetch all info to speed up the flow.

The **goods the program currently supports trading** are listed in `exchange_goods_dict` in [world_map.py](../../src/data/world_map.py).

Options: 「Buy/sell」 in 『⭐Region Building』『Buy only, no sell』『Wuling buy price』『Wuling sell price』『Wuling』『Valley 4 buy price』『Valley 4 sell price』『Valley 4』

### Buy materials

> Checklist: 「Region Building / Material Dispatch / Stable Material Demand」 is available. Enable 「Outpost Exchange」 in 『⭐Region Building』 to ensure enough dispatch tickets.

Whether to buy materials with dispatch tickets in 「Region Building / Material Dispatch / Stable Material Demand」. Buys the first item in the first row of 「Daily Consumables」, 「Industrial Goods」, and 「Humanities Products」 in order.

The 『Shopping whitelist』 option defaults to empty, meaning it buys the first material in the first row of 「Daily Consumables」 and 「Industrial Goods」; if 『Whether to buy gifts』 is `true`, it also buys the first material in the first row of 「Humanities Products」.

This option accepts several **regular expressions separated by English commas (,)**: if any of them matches a material in the first row, it is bought; if none match, it is skipped. Recommended: `刻写,助剂,理智,寻访,高级,高阶,折金票`.

**It is recommended to manually buy out one-time materials that do not refresh** to avoid weird issues (though it is compatible).

Options: 「Buy materials」 in 『⭐Region Building』『Shopping whitelist』『Whether to buy gifts』

### Stamina farming

See [Stamina Farming](stamina-farming.md).

### Event rewards

> Checklist: 「Event Center / Weekly Tasks」 is available.

Whether to claim rewards in the 「Event Center」 per the 『⭐Event rewards』 multi-select. All three options are selected by default.

Options: 『⭐Event rewards』, choices: 「Weekly rewards」, 「Stamina supply」, 「Scratch cards」

### Daily rewards

> Checklist: 「Operation Handbook / Daily」 and 「Pass」 are available.

Whether to claim rewards in 「Operation Handbook / Daily」 and 「Pass」.

Options: 『⭐Daily rewards』

### Teleport to the right transfer point of Dijiang

> Checklist: the Dijiang area is reachable.

Teleport to the right transfer point of 「Dijiang」.

Options: 『⭐Teleport to the right transfer point of Dijiang』

### Run external command

> Checklist: the external program can be launched directly from the command line.

Runs an external command once at the very start or the very end of the daily task, selected via the 「External command timing」 dropdown. Options control whether to wait for the command to exit, and whether to skip the launch when the target command is already running. It can be combined with other scripts that perform specific tasks via the command line for better daily handling.

Options: 『⭐Run external command』『External command』『External command starts at』『External command wait for exit』『Skip when external command is running』『External command timing』

Command examples (keep them short, following the command-line task launch style):

```bash
# MXU (Windows): autostart mode, specify the instance (task tab) name
mxu.exe --autostart --instance 日常任务

# MXU (Linux / macOS): specify instance, exit after run completes
./mxu --autostart -i 日常任务 --quit-after-run

# Generic: run a local script (any path you create, example)
python my_extra_script.py
```

Notes:

- Absolute paths or stable relative paths are recommended.
- 『External command starts at』 is optional; if filled, it is used as the command working directory; otherwise the default directory is used.
- Quote paths or arguments containing spaces according to the current system shell rules.
- `mxu.exe` is Windows-only; Linux / macOS usually use `./mxu`.
- `-i` / `--instance` specifies the instance (task tab) name.
- `-q` / `--quit-after-run` exits after the automated run completes.
- With 『External command wait for exit』 enabled, it waits for the command to finish and judges success/failure by the exit code.
- With 『Skip when external command is running』 enabled, if the target command is already running, this launch is skipped.
- Keep arguments short and avoid over-long single-line commands.

### Other options

 1. Terminate the game on exception
 2. Only exit the game
 3. Exit after completion

Related documents: [Stamina Farming](stamina-farming.md) / [Account Configuration User Guide](account-configuration.md) / [API reference](../dev/API.md)
