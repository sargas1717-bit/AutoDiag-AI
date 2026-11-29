# Spec Delta

## Purpose

La capacidad store-pos permite administrar productos y existencias separadas por taller, vender desde un POS y solicitar repuestos vinculados a reparaciones. Mantiene trazabilidad del inventario y controla las aprobaciones y cobros por rol.

## ADDED Requirements

### Requirement: Product Catalog
The system SHALL provide a searchable product catalog with product name, manufacturer, SKU, category, price, favorite status, and availability at the selected workshop.

#### Scenario: Search catalog by SKU
- **WHEN** an authenticated user searches by a product SKU
- **THEN** the catalog returns matching products and their availability only for the selected workshop

#### Scenario: Filter favorites
- **WHEN** a client filters the catalog to favorites
- **THEN** the catalog displays only favorite products available for browsing

### Requirement: Product Administration
The system SHALL allow only ADMIN to create, update, deactivate, or delete catalog products and change their prices.

#### Scenario: Advisor attempts to edit a product
- **WHEN** an ASESOR submits a product create, edit, or delete request
- **THEN** the system denies the request and leaves the catalog unchanged

#### Scenario: Administrator updates a product
- **WHEN** an ADMIN submits valid product data
- **THEN** the system saves the product and makes the updated data available in the catalog

### Requirement: Workshop-Isolated Stock
The system SHALL track each product's stock independently for each workshop and SHALL show availability only for the workshop in the current sale or repair order.

#### Scenario: View stock for an assigned repair
- **WHEN** a mechanic views products for an assigned repair order
- **THEN** the system shows availability from that order's workshop and does not expose stock balances from other workshops

#### Scenario: Same product at separate workshops
- **WHEN** the same product has different balances at two workshops
- **THEN** each catalog and order operation uses only the balance for its selected workshop

### Requirement: Inventory Movement Audit
The system SHALL record every stock entry, sale, repair consumption, return, or manual adjustment with quantity, reason, timestamp, workshop, and responsible user.

#### Scenario: Administrator records a stock entry
- **WHEN** an ADMIN records a valid stock receipt for a workshop
- **THEN** the system increases that workshop's stock and creates an auditable movement

#### Scenario: Advisor attempts a manual adjustment
- **WHEN** an ASESOR attempts to create a stock movement outside POS checkout
- **THEN** the system denies the request and leaves stock unchanged

### Requirement: Client Purchase Request
The system SHALL let a client manage only their own product cart and submit it as a request awaiting review by ADMIN or ASESOR without reducing stock.

#### Scenario: Client submits a cart
- **WHEN** a client submits a cart for a selected workshop
- **THEN** the system creates an order in `pendiente_aprobacion` and does not reduce stock

#### Scenario: Client accesses another client's cart
- **WHEN** a client requests another client's cart or order
- **THEN** the system denies access and returns no other client's purchase data

### Requirement: Staff Review of Client Requests
The system SHALL allow ADMIN and ASESOR to review client purchase requests and approve or reject their individual items before collection.

#### Scenario: Advisor approves requested items
- **WHEN** an ASESOR approves valid requested items
- **THEN** the order becomes `aprobada` when all items requiring review are resolved and approved items are ready for collection

#### Scenario: Rejected request item
- **WHEN** ADMIN or ASESOR rejects a requested item
- **THEN** that item is excluded from the amount due and no stock is deducted for it

### Requirement: Mechanic Repair-Part Request
The system SHALL let a mechanic add available products only to an active repair order assigned to that mechanic, with each added item awaiting the owning client's decision.

#### Scenario: Mechanic suggests a repair part
- **WHEN** the assigned mechanic adds an available product to a repair order
- **THEN** the system creates a linked order item in `pendiente_aprobacion` and does not yet reduce stock

#### Scenario: Mechanic accesses an unassigned repair
- **WHEN** a mechanic attempts to add a product to a repair order not assigned to them
- **THEN** the system denies the request and creates no order item

### Requirement: Client Repair-Part Decision
The system SHALL let only the client who owns a linked repair order approve or reject its pending product items.

#### Scenario: Client approves a suggested part
- **WHEN** the owning client approves a pending repair item
- **THEN** the system atomically deducts its quantity from that workshop's stock, records a repair-consumption movement, and includes its historical line amount in the repair total

#### Scenario: Client rejects a suggested part
- **WHEN** the owning client rejects a pending repair item
- **THEN** the system records the rejection without reducing stock or adding the item to the repair total

### Requirement: Order and Line Approval States
The system SHALL keep each order item's approval state independently from the order state and SHALL use the order states `pendiente_aprobacion`, `aprobada`, `pagada`, and `cancelada`.

#### Scenario: Mixed item decisions
- **WHEN** an order contains items with different approval outcomes
- **THEN** the system preserves each item's decision and calculates the amount due from approved items only

#### Scenario: Pay an approved order
- **WHEN** ADMIN or ASESOR completes collection for an approved order with sufficient stock
- **THEN** the system marks the order `pagada` and records sale movements for items not already consumed by repair approval

### Requirement: Tax Configuration and POS Totals
The system SHALL use an editable IVA percentage per workshop, allow ADMIN or ASESOR to apply or exempt IVA per sale, and preserve the applied rate, exemption, tax, discount, subtotal, and total on the order.

#### Scenario: Taxable sale
- **WHEN** a POS sale is calculated with IVA enabled
- **THEN** the total includes the configured workshop rate and the order retains that rate and calculated tax

#### Scenario: Tax-exempt sale
- **WHEN** ADMIN or ASESOR marks a sale as exempt
- **THEN** the order records the exemption and calculates no IVA for that sale

### Requirement: Inventory Safety
The system SHALL prevent a stock deduction that would make a workshop's available quantity negative and SHALL commit each stock-affecting approval or checkout atomically with its movement record.

#### Scenario: Insufficient stock at checkout
- **WHEN** a payment or approval is attempted for a quantity greater than the available stock
- **THEN** the operation fails without marking the order paid or partially changing stock or movement history

### Requirement: POS Interface
The system SHALL provide a POS layout with product search by name, manufacturer, or SKU, stock indicators, and a side panel showing cart lines and the charge summary.

#### Scenario: Operate the POS
- **WHEN** ADMIN or ASESOR opens the POS
- **THEN** the interface presents the catalog and cart summary using the existing dark visual theme
