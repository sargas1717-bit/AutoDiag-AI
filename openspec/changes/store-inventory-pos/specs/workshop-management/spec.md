# Spec Delta

## MODIFIED Requirements

### Requirement: Budget Management
The system SHALL allow addition of items (parts and labor) to order budget with unit price, quantity, and client approval, and SHALL calculate the repair amount due from approved manual entries and approved linked store items exactly once.

#### Scenario: Budget item approval
- **WHEN** mechanic adds item to budget
- **THEN** system records item type (REPUESTO/MANO_OBRA), description, quantity, price, and approval flag

#### Scenario: Repair total combines approved charges
- **WHEN** the amount due for a repair order is calculated
- **THEN** the system sums approved manual budget items and approved product items linked through store orders, excludes pending or rejected items, and does not count a product as both a manual budget item and a store item
