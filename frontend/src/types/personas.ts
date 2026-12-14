/**
 * Purpose:
 *   Canonical governance persona definitions matching the backend RBAC registry.
 *
 * Responsibilities:
 *   - Defines the four demo personas (`Global_VP`, `APAC_Manager`, `EMEA_Analyst`,
 *     `Auditor_RO`) with their exact display labels, roles, RLS region scopes, and
 *     PII clearance flags.
 */

export type PersonaId =
  | "Global_VP"
  | "APAC_Manager"
  | "EMEA_Analyst"
  | "Auditor_RO";

export interface PersonaDefinition {
  id: PersonaId;
  label: string;
  /** Human-readable name shown in the cockpit chrome. */
  displayName: string;
  /** Two-letter monogram for avatars. */
  initials: string;
  role: string;
  /** Sentence-case role label for display. */
  roleLabel: string;
  allowedRegions: string;
  piiCleared: boolean;
  canViewAuditLedger: boolean;
  description: string;
}

export const PERSONAS: readonly PersonaDefinition[] = [
  {
    id: "Global_VP",
    label: "Global_VP [PII: Yes]",
    displayName: "Global VP",
    initials: "GV",
    role: "executive",
    roleLabel: "Executive",
    allowedRegions: "APAC, EMEA, NA, LATAM",
    piiCleared: true,
    canViewAuditLedger: true,
    description: "Full global RLS visibility, PII cleared, audit ledger access.",
  },
  {
    id: "APAC_Manager",
    label: "APAC_Manager [PII: No]",
    displayName: "APAC Manager",
    initials: "AM",
    role: "regional_manager",
    roleLabel: "Regional manager",
    allowedRegions: "APAC",
    piiCleared: false,
    canViewAuditLedger: false,
    description: "Restricted to APAC region with PII masking enforced.",
  },
  {
    id: "EMEA_Analyst",
    label: "EMEA_Analyst [PII: No]",
    displayName: "EMEA Analyst",
    initials: "EA",
    role: "regional_analyst",
    roleLabel: "Regional analyst",
    allowedRegions: "EMEA",
    piiCleared: false,
    canViewAuditLedger: false,
    description: "Restricted to EMEA region with PII masking enforced.",
  },
  {
    id: "Auditor_RO",
    label: "Auditor_RO",
    displayName: "Auditor (read-only)",
    initials: "AU",
    role: "auditor",
    roleLabel: "Compliance auditor",
    allowedRegions: "APAC, EMEA, NA, LATAM",
    piiCleared: false,
    canViewAuditLedger: true,
    description: "Read-only global compliance & cryptographic audit verification.",
  },
] as const;

export const PERSONA_BY_ID: Record<PersonaId, PersonaDefinition> = {
  Global_VP: PERSONAS[0],
  APAC_Manager: PERSONAS[1],
  EMEA_Analyst: PERSONAS[2],
  Auditor_RO: PERSONAS[3],
};

export function getPersonaDefinition(id: PersonaId): PersonaDefinition {
  return PERSONA_BY_ID[id];
}
