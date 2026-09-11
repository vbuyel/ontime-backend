# Workflow branches
'main' - production ONLY (DO NOT merge your branches here)

'dev' - development with workable code (like BETA/DEMO)

'your-branch' - your own branch created from 'dev'

### Start new task?
- create 'your-branch' from 'dev'

### Task is completed?
- BE SURE YOUR CODE WORKS CORRECTLY!
- do PULL REQUEST from 'your-branch' to 'dev' branch


# Abstract Core Architecture

```mermaid
flowchart TB
    Organization[Organizations]
    Catalog[Catalog]
    Customer[Customers]
    Personnel[Personnel]
    Availability[Availability]
    Booking[Bookings]
    Notification[Notifications]
    Integration[Integrations]
    Audit[Audit and Reporting]

    Catalog -->|"services"| Organization
    Personnel -->|"staff"| Organization

    Availability -->|"service rules"| Catalog
    Availability -->|"personnel"| Personnel

    Booking -->|"customer identity"| Customer
    Booking -->|"selected service"| Catalog
    Booking -->|"valid time slot"| Availability

    Availability -.->|"email"| Notification
    Availability -.->|"payments"| Integration
    Availability -.->|"logs"| Audit
```

## Core modules

- **Organizations** — owns service-provider organizations, locations, and organization-level settings.
- **Catalog** — owns offered services, durations, buffers, and booking constraints.
- **Customers** — owns client identity, contact information, preferences, and consent.
- **Personnel** — owns staff, rooms, equipment, skills, capacity, and service eligibility.
- **Availability** — combines schedules, exceptions, service rules, and resources to produce valid slots.
- **Bookings** — owns the appointment lifecycle: hold, confirmation, rescheduling, cancellation, and completion.
- **Notifications** — reacts to booking events and coordinates confirmations, reminders, and cancellations.
- **Integrations** — isolates external calendars, communication providers, payments, and partner systems.
- **Audit and Reporting** — consumes domain events to build audit history and reporting views.

## OOP and SOLID boundaries

- **OOP** — each module encapsulates its state and behavior through aggregate roots, entities, immutable value objects, and domain services.
- **SRP** — every module has one business responsibility; every use-case class handles one operation.
- **OCP** — scheduling, cancellation, notification, and resource-selection rules are replaceable policy objects.
- **LSP** — implementations can replace one another when they preserve the same module contract.
- **ISP** — modules expose small, use-case-specific interfaces instead of broad service interfaces.
- **DIP** — modules depend on contracts and abstractions, never on another module’s internal classes or external providers.

Solid arrows represent direct use of another module’s public contract. Dashed arrows represent domain-event communication, keeping secondary modules loosely coupled to the booking core.
