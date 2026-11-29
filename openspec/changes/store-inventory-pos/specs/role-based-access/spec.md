# Spec Delta

## ADDED Requirements

### Requirement: Store and Inventory Authorization
The system SHALL enforce store permissions on every request: ADMIN manages products and inventory; ASESOR operates the POS and collects payments; MECANICO reads stock and proposes parts only for assigned repairs; CLIENTE accesses only their own cart and repair-item decisions.

#### Scenario: Administrator manages inventory
- **WHEN** an ADMIN requests a product, stock, movement, POS, or payment operation
- **THEN** the system permits only operations valid for that resource and records the responsible user for inventory changes

#### Scenario: Advisor operates checkout without warehouse access
- **WHEN** an ASESOR creates a direct sale, reviews a client request, or collects an approved order
- **THEN** the system permits the POS operation but denies product CRUD and manual inventory movements

#### Scenario: Mechanic reads stock and suggests a part
- **WHEN** a MECANICO reads stock or adds a product to a repair assigned to them
- **THEN** the system permits read access or creates an item pending client approval, without permitting price edits or manual stock changes

#### Scenario: Client accesses own store data
- **WHEN** a CLIENTE views their cart or responds to a product item on their repair
- **THEN** the system permits access only to their own cart and repair orders and denies access to other clients' data

#### Scenario: Role submits a forbidden store action
- **WHEN** a user submits a store action not allowed for their role
- **THEN** the system returns a permission denial and leaves products, orders, stock, and movement history unchanged
