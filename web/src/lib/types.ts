export type Role = "owner" | "editor" | "viewer";

export interface PersonPublic { pid: string; name: string; has_login: boolean }
export interface HouseholdPerson extends PersonPublic { pending_email?: string | null; you: boolean }
export interface HouseholdInvite { pid: string; as_name: string; invited_by: string | null }
export interface Me {
  person: PersonPublic & { email: string };
  household: HouseholdPerson[];
  household_invites: HouseholdInvite[];
}

export interface CookbookSummary { cbid: string; name: string; default: boolean; role: Role; owner: string }
export interface Member extends PersonPublic { role: Role; show_family_ratings: boolean }
export interface Invite { email: string; role: Role; show_family_ratings: boolean }
export interface CookbookDetail {
  cookbook: { cbid: string; name: string; default: boolean; role: Role };
  members: Member[];
  invites: Invite[];
}
