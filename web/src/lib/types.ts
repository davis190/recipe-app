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

export interface SourceMeta {
  kind?: "url" | "text" | "photo" | "pdf" | "video" | "social"; url?: string; platform?: string; site?: string | null; page_title?: string | null;
  posted_at?: string | null; duration_s?: number; pages?: number;
  image?: string | null; creator?: { name: string | null; handle: string | null }; imported_at?: string;
}
export type RatingValue = "awesome" | "good" | "meh" | "bad";
export interface RatingChip { pid: string; name: string; value: RatingValue; you: boolean; rated_by?: string }
export interface Rater { pid: string; name: string; you: boolean }
export interface TagRef { slug: string; name: string }
export interface Tag extends TagRef { source: "ai" | "person"; count?: number }
export interface RecipeSummary {
  rid: string; title: string; image?: string | null; source: SourceMeta; total_min?: number | null;
  ratings?: RatingChip[]; cookbooks?: { cbid: string; name: string; tags: TagRef[]; next?: number | null }[];
}
export interface UploadSlot { key: string; name: string; url: string; fields: Record<string, string> }
export interface ImportJob { id: string; status: "queued" | "running" | "done" | "failed"; error?: string | null; stage?: string | null; kind?: string;
  recipes?: { rid: string; title: string; review: number }[] | null }
export type ImportStart = { status: "queued"; job: ImportJob } | { status: "duplicate"; existing: RecipeSummary[] };

export interface Cell { kind: "ingredient" | "step" | "filler"; id: string | null; row: number; rowspan: number; col: number; colspan: number }
export interface TableLayout { prep: string[]; rows: string[]; ncols: number; cells: Cell[]; prefer: "table" | "list"; issues: string[] }
export interface ViewIngredient { id: string; amount: string; item: string; note?: string | null; group?: string | null; text: string; prov?: string; estimated: boolean }
export interface ViewStep { id: string; kind: "prep" | "step"; action: string; detail: string; temp: string | null; time: string | null }
export interface ReviewItem { field: string; reason: string }
export interface RecipeView {
  title: string; summary?: string | null;
  servings: { value: number | null; base: number | null; text?: string | null; prov: string };
  times: Record<"prep" | "cook" | "total", { text: string | null; prov: string }>;
  equipment: string[]; ingredients: ViewIngredient[]; steps: ViewStep[]; instructions: string[]; notes: string[];
  review: ReviewItem[]; table: TableLayout; scale: number; system: "both" | "us" | "metric";
  read_from?: "photo" | "pdf" | "video" | "social" | null;
}
export interface RecipeResponse {
  rid: string;
  meta: { title: string; owner: string; main: number; versions: number; source: SourceMeta; image?: string | null; created_at: string;
    media: { type: string; url: string }[] };
  version: { n: number; kind: string; revision: number };
  role: Role; is_owner: boolean; cookbooks: { cbid: string; name: string; role: Role; tags: TagRef[]; cook_next: boolean }[];
  ratings: RatingChip[]; raters: Rater[]; similar: { rid: string; title: string }[];
  view: RecipeView;
}
