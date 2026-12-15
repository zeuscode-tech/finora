# Finora user guide and isolated demo

For synthetic demonstration only. This is management reporting, not statutory
profit, tax filing, nor an investment recommendation. No merchant, banking or
model account is needed. Prices and invoices displayed in local test billing
are illustrative.

## Start a fresh demo

Use a disposable machine/Compose project with no existing Finora data. Copy
`.env.example` to `.env`, replace example secrets and credentials, and use a
unique Compose project name, e.g. `finora-dry-demo`. Never use public credentials
or enable external providers. This developer demo uses local Mailpit and is not
the production-shaped release stack.

```sh
docker compose -p finora-dry-demo up --build -d
docker compose -p finora-dry-demo exec api python manage.py migrate
docker compose -p finora-dry-demo exec api python manage.py seed_currencies
```

At http://localhost:3000, create and verify a synthetic user; inspect the
verification email at http://localhost:8025. Create a workspace. If the frontend
is unreachable, check `docker compose -p finora-dry-demo ps` and startup logs,
and avoid exposing the database, object store or Mailpit to the internet.

## Demonstration walkthrough

1. **Accounts → Add account:** create a USD account with an opening date before
   April 2024 and an opening balance of 1000.00. Opening stock is not income.
2. **Imports → New import:** save this text as a new local CSV; upload it and
   choose the account. Map columns Date, Description and Amount; the optional
   ID is column four. Select account currency if missing; review then post.

   ```csv
   Date,Description,Amount,ID
   2024-04-01,Synthetic demo receipt,200,DEMO-1
   ```

3. Open the transaction from **Transactions**, choose **Edit classification**
   and classify this synthetic receipt as operating revenue. The native closing
   ledger balance is 1200.00. An exact re-import does not create another
   posting; ambiguous overlaps need review.
4. In **Reconciliation**, use the April period, record the independently known
   closing balance and review evidence. Record account coverage only if the
   complete source for the period was actually verified. An observed variance
   is not automatically a fee or cash movement.
5. In **Overview**, **Cash flow** or **Operating result**, filter to the period,
   inspect source evidence and queue a CSV or PDF export. Download only when
   marked ready; current access and expiry still apply. Missing FX is unknown,
   not zero, and a known subtotal is not an assertion of complete performance.
6. **Assistant:** use guided questions in the separately configured local
   deterministic evidence demo; choose period and accounts and open cited
   sources. It cannot post anything. Disabled mode does not give simulated
   answers. **Billing:** show plan/usage in local test mode and label each
   invoice as simulated. Do not enter card data. Local synthetic setup and
   operator commands are in [Assistant operations](75_Stage_08_Assistant_Operations_Runbook.md)
   and [Billing operations](82_Stage_09_Billing_Operations_Runbook.md).

Stop the demo with `docker compose -p finora-dry-demo down`. Remove demo data
only after confirming that the Compose project and volumes belong exclusively
to disposable demo fixtures; normal shutdown does not delete volumes.

## For the client

Finora records native cash movements, imports spreadsheets, reconciles periods,
and produces evidence-backed management reports and exports. You can demonstrate
these workflows without a payment, bank or AI-provider account. Live connections
and paid service are outside this engineering demo.

Finora помогает вести управленческий учёт: загрузить выписку, сверить период и
получить отчёт с источниками. На демо используются только тестовые данные.
Подключение банка, реальные платежи и запуск для клиентов не входят в демо.

## Verification boundary

Domain walkthroughs and screenshots from the accepted Stage 09 tree are
documented in [PR #13](https://github.com/zeuscode-tech/finora/pull/13).
The Stage 10 collector is an additional test, not evidence until executed against
the connected stack. It does not replace the more specific recovery and
permissions drills; independent accessibility review and real-device validation
are not implied by responsive screenshots.
