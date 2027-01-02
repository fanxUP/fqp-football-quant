export type Side = 'home' | 'away';
export type Pair<T> = Partial<Record<Side,T>>;
export interface Game {
  fixture: number | null; official: number | null; teams: number[] | null;
  home: string; away: string; league: string; kickoff: string; code?: string;
}
export interface Player {
  source_key: string; name: string; position?: string; number?: string; slot?: string;
  photo?: string; photo_url?: string; provider_photo_url?: string;
}
export interface Sheet {
  at?: string; starters: Player[]; bench?: Player[] | null; formation?: string;
  kind?: 'predicted' | 'historical' | 'unknown' | 'confirmed';
  source?: string;
}
export interface Board {
  fixture: number; kickoff: string; teams: number[];
  badges: Pair<string>; live: Pair<Sheet>; post: Pair<Sheet>;
  injuries: Pair<{source:string; at:string; names:string[]}[]>;
  season?: Pair<{played:number; points:number; goals:number; against:number}>;
  titan_teams?: Pair<number>;
  stats?: Pair<{shots?:number; on_target?:number; corners?:number}>;
  stats_source?: string;
  recent_stats?: Pair<{samples:number; shots?:number; on_target?:number; corners?:number}>;
  form?: { samples:Pair<number[][]>; cutoff:string; probabilities:Record<string,number>; prior_only:boolean };
}
