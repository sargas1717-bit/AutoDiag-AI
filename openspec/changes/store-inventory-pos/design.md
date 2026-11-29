# Design

## Context

See `proposal.md` for motivation and `specs/` for the required behavior. The project is Django 6.1 with SQLite, roles in `accounts.PerfilUsuario`, workshop locations in `workshop.Taller`, and repair orders in `workshop.OrdenFalla`. Existing `ItemPresupuestoRepuestos` stores manual parts/labor and a boolean client approval; `OrdenFalla.total_presupuesto` currently sums all those lines. There is no store app, product inventory, or payment record.

## Goals / Non-Goals

**Goals:**
- Keep each product balance scoped to one `Taller` and preserve order-line prices and approval history.
- Reuse existing accounts, repair orders, role helpers, templates, and synchronous Django request/response conventions.
- Protect stock, money totals, and payment transitions with server-side authorization and atomic operations.
- Preserve the current estimate while providing a separate approved amount due.

**Non-Goals:**
- Add new user roles, real-time inventory synchronization, external payment gateways, or a full accounting ledger.
- Copy store products into `ItemPresupuestoRepuestos`; physical stock items remain represented by store order lines.
- Apply POS IVA configuration to manual repair-budget lines. IVA configuration in this change applies to store orders.

## Decisions

### Store data model

- Add a `store` Django app and register it in `INSTALLED_APPS`.
- `Product` owns catalog identity and current descriptive data: name, manufacturer, unique SKU, category, sale price, image, favorite, and active state. Use a category relation rather than duplicating category strings.
- `WorkshopStock` relates `Product` to `Taller` and stores its quantity and unit; enforce one row per product/workshop. Do not store a global balance on `Product`.
- `InventoryMovement` records a positive quantity, movement type, reason, timestamp, responsible user, and the affected `WorkshopStock`; optional references associate sale or repair consumption with its source.
- `Order` stores workshop, optional customer, creator/seller, optional `OrdenFalla`, state, and monetary totals. `OrderItem` stores product, quantity, immutable unit-price snapshot, description snapshot, and its own approval state. Keep item approval separate from the order lifecycle.
- Add one IVA configuration per workshop. An initial zero rate avoids assuming a tax jurisdiction; ADMIN sets the workshop's rate. Each order snapshots the configured rate, exemption flag, discount, tax, subtotal, and total so later configuration changes cannot rewrite history.
- Prefer product deactivation over hard deletion once referenced by an order or movement; protect historical foreign keys and permit deletion only when no history depends on the product.

### Approval and payment lifecycle

- Client-submitted carts enter `pendiente_aprobacion` and await ADMIN/ASESOR review. Mechanic-suggested repair lines await the owning CLIENTE. POS-created direct-sale lines are confirmed by the cashier.
- Use distinct item approval states for staff review, client review, approved, and rejected. Derive the order state from the lines and workflow: pending while a required decision remains, approved when at least one payable item is approved and review is complete, canceled when no payable item remains or the order is canceled, and paid only after collection. Store who made a decision and when.
- Only ADMIN/ASESOR may mark an approved order paid. Record the responsible cashier and collection time on the order; no external payment gateway or payment-method workflow is added.
- For direct sales and client requests, stock is checked and deducted when collection succeeds. For a repair suggestion, client approval immediately deducts stock and creates a repair-consumption movement, as required; that line must not be deducted again when the associated order is later paid. A later return is a separate, auditable movement.

### Repair totals without duplication

- Keep `ItemPresupuestoRepuestos` for manual repair parts and labor. Never mirror a `store.OrderItem` into that model.
- Preserve the existing estimate calculation as an estimate that may include pending lines. Add a distinct repair amount-due calculation using only approved manual entries plus approved store lines associated with that repair. Sum each source once; the store component uses its persisted order totals, including its applicable IVA/discount, and a product line's historical amount is not copied into the manual budget.
- Update the repair detail and report surfaces to distinguish the estimate from the amount due. This preserves the existing estimate while displaying approved-only charges; recording or closing a repair payment remains out of scope.

### Stock consistency and permissions

- Centralize stock-affecting actions in transactional services used by views for receipts, adjustments, approval, returns, and collection. Update the scoped balance and create its movement in one database transaction.
- Use a conditional database update that succeeds only when the workshop balance is sufficient, then write the movement in the same transaction. Do not rely solely on `select_for_update`, which SQLite does not enforce as a row lock.
- Apply existing `rol_de`/role permission patterns in every view/service boundary, not just templates. ADMIN manages products, configuration, and stock; ASESOR uses POS and collection only; MECANICO reads relevant stock and proposes items on assigned active repairs; CLIENTE reads the catalog and accesses only their own cart and repair approvals.
- Keep templates in the existing `base.html` shell and use its dark palette. Build the POS as a searchable catalog with stock badges and a cart/charge panel; do not introduce a frontend framework.

### Alternatives considered

- A stock field directly on `Product` was rejected because multiple `Taller` records already exist and balances must not be shared across them.
- Copying store products into the workshop budget was rejected because it would create two sources of truth and risk double-counting.
- Removing the existing estimate or redefining it as the final bill was rejected to preserve current behavior; a separate approved amount due makes the distinction explicit.
- Reusing one boolean approval flag was rejected because client requests need staff review while mechanic suggestions need client review, and both must retain item-level decisions.

## Risks / Trade-offs

- [An approval and its stock movement could diverge] → Keep both writes in a single transaction and test rollback when movement creation fails.
- [Concurrent checkout could oversell stock] → Use a conditional balance update scoped to the workshop and fail the whole transaction if quantity is insufficient.
- [The existing estimate may differ from the payable amount] → Present the estimate and approved amount due as separate values; pending/rejected lines never enter the amount due.
- [Existing boolean approvals cannot express rejection] → Leave manual budget approval behavior compatible for this change and use the explicit item state for store lines.
- [SQLite has limited row-level locking] → Use conditional updates and database constraints for stock invariants; verify behavior with the configured test database.

## Migration Plan

1. Add and migrate the `store` app with categories, products, per-workshop stock, movements, IVA configuration, orders, and order items; no existing store data needs backfill.
2. Add the amount-due calculation and its presentation without deleting or reinterpreting existing manual budget records.
3. Add role-protected catalog, inventory, order, approval, and collection endpoints and the POS templates.
4. Verify migrations, Django checks, stock invariants, approval boundaries, order totals, and existing workshop tests before deployment.
5. Roll back by disabling store routes and reversing the new app migrations if no store history must be retained. Preserve order history rather than hard-deleting records after sales begin.
