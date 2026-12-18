export type Role = "owner" | "editor" | "viewer";

export interface PersonPublic { pid: string; name: string; has_login: boolean }
export interface HouseholdPerson extends PersonPublic { pending_email?: string | null; you: boolean }
export interface HouseholdInvite { pid: string; as_name: string; invited_by: string | null }
export interface Me {
  person: PersonPublic & { email: string };
  household: HouseholdPerson[];
  household_invites: HouseholdInvite[];
  inbox_unseen?: number;
  health?: { linked: boolean };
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
  cooked?: boolean;
}
export interface UploadSlot { key: string; name: string; url: string; fields: Record<string, string> }
export interface ImportJob { id: string; status: "queued" | "running" | "done" | "failed"; error?: string | null; stage?: string | null; kind?: string;
  recipes?: { rid: string; title: string; review: number }[] | null }
export type ImportStart = { status: "queued"; job: ImportJob } | { status: "duplicate"; existing: RecipeSummary[] };

export interface Cell { kind: "ingredient" | "step" | "filler"; id: string | null; row: number; rowspan: number; col: number; colspan: number }
export interface TableLayout { prep: string[]; rows: string[]; ncols: number; cells: Cell[]; prefer: "table" | "list"; issues: string[] }
export interface ViewIngredient { id: string; amount: string; item: string; note?: string | null; group?: string | null; text: string; prov?: string; estimated: boolean }
export interface ViewStep { id: string; kind: "prep" | "step"; action: string; detail: string; inputs: string[]; temp: string | null; time: string | null }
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
  meta: { title: string; owner: string; main: number; versions: number; pinned?: boolean; source: SourceMeta; image?: string | null; created_at: string;
    media: { type: string; url: string }[] };
  version: { n: number; kind: string; revision: number; main: boolean; summary?: string | null; based_on?: number | null; changes: Change[] };
  role: Role; is_owner: boolean; cookbooks: { cbid: string; name: string; role: Role; tags: TagRef[]; cook_next: boolean }[];
  other_cookbooks: number;
  cooked: CookedSummary;   // cookbooks holding it that you aren't in (a count only)
  ratings: RatingChip[]; raters: Rater[]; similar: { rid: string; title: string }[];
  view: RecipeView;
  versions: VersionInfo[]; feedback: Feedback[]; proposals: Proposal[]; house: HouseConflict[];
  nutrition?: Nutrition | null;
}
export interface NutrientValue { value: number; low?: number | null; high?: number | null; unit: string; complete: boolean }
export interface Nutrition {
  status: "estimating" | "ready" | "error" | "no_servings"; servings?: number | null; error?: string;
  per_serving?: Record<string, NutrientValue>; labels?: Record<string, string>;
  coverage?: { complete: string[]; partial: string[]; missing: string[] };
  not_counted?: { item: string; why: string }[];
}
export interface Change { label: string; reason: string }
export interface VersionInfo { n: number; kind: "import" | "variation"; created_at: string; by: string; summary: string;
  based_on?: number | null; changes: Change[]; main: boolean; ratings: RatingChip[] }
export interface Feedback { fbid: string; n: number; text: string; at: string; status: string; prop?: string | null; by: string; you: boolean;
  pref?: { statement: string; items: string[] } }
export interface Proposal { propid: string; base: number; fbid?: string | null; prefid?: string | null;
  status: "drafting" | "ready" | "nothing" | "failed" | "accepted" | "discarded"; summary?: string | null; error?: string | null;
  at: string; n?: number | null; changes: Change[] }
export interface Preference { prefid: string; statement: string; items: string[]; pid: string | null; who: string }
export interface HouseConflict extends Preference { ingredients: string[] }
export interface InboxItem { rid: string; title: string; fbid: string; text: string; at: string; by: string; status: string; seen: boolean }
export interface GroceryItem { key: string; amount: string; item: string; note?: string | null; qty?: number | null; unit?: string | null }
export interface Grocery { groups: { aisle: string; label: string; items: GroceryItem[] }[]; checked: string[]; text: string }
export interface ShareLink { token: string; n: number | null; at: string; path: string; yours?: boolean }
export interface PublicRecipe { title: string; image?: string | null; source: SourceMeta; view: RecipeView }
export interface Store { id: string; chain: string; name: string; address: string }
export interface ShopStatus { available: boolean; linked: boolean; store: Store | null; cart_url?: string }
export interface ShopProduct { upc: string; brand: string; description: string; size: string; price: number | null;
  promo: number | null; image: string; pickup: boolean; in_stock: boolean; quantity: number }
export interface ShopItem extends GroceryItem { products: ShopProduct[]; pick: number; remembered?: boolean; have?: boolean; error?: string }
export interface ShopMatch { store: Store; items: ShopItem[]; cart_url: string }
export interface CookedEntry { cid: string; by: string; you: boolean; cooked: boolean; day: string; note: string }
export interface CookedSummary { count: number; last: string | null; before: boolean; entries: CookedEntry[] }
