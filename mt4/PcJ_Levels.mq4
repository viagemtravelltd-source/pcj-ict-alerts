//+------------------------------------------------------------------+
//| PcJ_Levels.mq4 — PcJ Trading Intelligence levels on a live chart |
//| DRAWING ONLY: this EA never opens, changes or closes a trade.     |
//| Reads https://raw.githubusercontent.com/viagemtravelltd-source/  |
//|   pcj-ict-alerts/main/liquidity-map/state/mt4/<SYMBOL>.txt       |
//| (written by the scanners every 15 minutes) and draws:            |
//|   session highs/lows, previous day/week/month + Asia levels,     |
//|   ICT D1/H4 order blocks and FVGs, v3.11 zones and PDH/PDL,      |
//|   WEIGHTY, v3.11, ICT and Liquidity Map setups, and a panel.     |
//| Each layer has an on-chart button to show or hide it.            |
//| Setup: Tools > Options > Expert Advisors > tick "Allow WebRequest|
//|   for listed URL" and add https://raw.githubusercontent.com      |
//+------------------------------------------------------------------+
#property copyright "PcJ Trading Intelligence"
#property version   "1.00"
#property strict

input string BaseURL        = "https://raw.githubusercontent.com/viagemtravelltd-source/pcj-ict-alerts/main/liquidity-map/state/mt4/";
input string SymbolOverride = "";      // leave empty: worked out from the chart symbol (XAUUSDm -> XAUUSD)
input int    RefreshSeconds = 60;      // how often the file is read (the scanners update it every 15 min)
input int    BarsBack       = 60;      // how far back (in bars) lines and zones start
input bool   ShowSessions   = true;    // Asia / London / NY AM / NY PM highs and lows
input bool   ShowHTF        = true;    // PDH/PDL, PWH/PWL, PMH/PML, Asia, H1 swings
input bool   ShowArrays     = true;    // ICT D1/H4 order blocks and FVGs
input bool   ShowV311Zones  = false;   // v3.11 support / resistance zones
input bool   ShowV311PD     = false;   // v3.11 PDH / PDL with status
input bool   ShowWEIGHTY    = true;    // WEIGHTY gold trades
input bool   ShowV311       = true;    // v3.11 setups (pending / waiting / open)
input bool   ShowICT        = true;    // ICT FIRED and gold sweep entries
input bool   ShowLM         = false;   // Liquidity Map setups (Dayo's scanner)
input bool   ShowPanel      = true;    // bias / status panel
input int    FontSize       = 8;

#define NL 10
string LAYER[NL] = {"SES", "HTF", "ARR", "V311Z", "V311L", "WEIGHTY", "V311", "ICT", "LM", "PANEL"};
string LABEL[NL] = {"Sessions", "HTF lvls", "Arrays", "v3.11 zn", "v3.11 PD", "WEIGHTY", "v3.11", "ICT", "LM", "Panel"};
bool   ON[NL];
color  COL[NL]   = {clrDodgerBlue, clrGold, clrGray, clrGray, clrOrange, clrMagenta, clrMediumPurple, clrDeepSkyBlue, clrLimeGreen, clrWhite};
string PFX = "PCJ_";
string Lines[];
string Sym = "";
string Status = "starting…";
datetime LastOK = 0;

string KNOWN[] = {"XAUUSD","XAGUSD","EURUSD","GBPUSD","AUDUSD","NZDUSD","USDCAD","USDCHF","USDJPY","EURGBP","EURAUD","EURNZD","EURCAD",
                  "EURCHF","EURJPY","GBPAUD","GBPNZD","GBPCAD","GBPCHF","GBPJPY","AUDNZD","AUDCAD","AUDCHF","AUDJPY","NZDCAD","NZDCHF",
                  "NZDJPY","CADCHF","CADJPY","CHFJPY","USOIL","USTEC","BTCUSD"};

string Detect()
{
   if(StringLen(SymbolOverride) > 0) return SymbolOverride;
   string s = Symbol(); StringToUpper(s);
   for(int i = 0; i < ArraySize(KNOWN); i++) if(StringFind(s, KNOWN[i]) == 0) return KNOWN[i];
   if(StringFind(s, "GOLD") == 0) return "XAUUSD";
   if(StringFind(s, "SILVER") == 0) return "XAGUSD";
   if(StringFind(s, "NAS100") == 0 || StringFind(s, "US100") == 0 || StringFind(s, "NDX") == 0) return "USTEC";
   if(StringFind(s, "XTI") == 0 || StringFind(s, "WTI") == 0 || StringFind(s, "USOIL") == 0 || StringFind(s, "CL") == 0) return "USOIL";
   if(StringFind(s, "BTC") == 0) return "BTCUSD";
   return StringSubstr(s, 0, 6);
}

string GVName(int i) { return "PCJ_" + Sym + "_" + LAYER[i]; }

int OnInit()
{
   Sym = Detect();
   bool def[NL]; def[0]=ShowSessions; def[1]=ShowHTF; def[2]=ShowArrays; def[3]=ShowV311Zones; def[4]=ShowV311PD;
   def[5]=ShowWEIGHTY; def[6]=ShowV311; def[7]=ShowICT; def[8]=ShowLM; def[9]=ShowPanel;
   for(int i = 0; i < NL; i++) ON[i] = GlobalVariableCheck(GVName(i)) ? (GlobalVariableGet(GVName(i)) > 0.5) : def[i];
   EventSetTimer(RefreshSeconds < 15 ? 15 : RefreshSeconds);
   Fetch(); Draw();
   return(INIT_SUCCEEDED);
}

void OnDeinit(const int reason) { EventKillTimer(); ObjectsDeleteAll(0, PFX); Comment(""); }
void OnTick() {}
void OnTimer() { Fetch(); Draw(); }

void OnChartEvent(const int id, const long &lparam, const double &dparam, const string &sparam)
{
   if(id == CHARTEVENT_OBJECT_CLICK && StringFind(sparam, PFX + "BTN_") == 0)
   {
      int i = (int)StringToInteger(StringSubstr(sparam, StringLen(PFX + "BTN_")));
      if(i >= 0 && i < NL) { ON[i] = !ON[i]; GlobalVariableSet(GVName(i), ON[i] ? 1 : 0); Draw(); }
   }
   if(id == CHARTEVENT_CHART_CHANGE) Draw();
}

void Fetch()
{
   char data[], res[]; string hdr;
   string url = BaseURL + Sym + ".txt?t=" + IntegerToString((long)TimeCurrent() / 60);
   ResetLastError();
   int code = WebRequest("GET", url, "", "", 8000, data, 0, res, hdr);
   if(code == -1)
   {
      int e = GetLastError();
      Status = (e == 4060 || e == 5203) ? "Allow WebRequest for https://raw.githubusercontent.com (Tools > Options > Expert Advisors)"
                                        : "No connection (error " + IntegerToString(e) + ") — keeping the last levels";
      return;
   }
   if(code != 200) { Status = "No PcJ file for " + Sym + " (HTTP " + IntegerToString(code) + ")"; return; }
   string txt = CharArrayToString(res, 0, WHOLE_ARRAY, CP_UTF8);
   StringReplace(txt, "\r", "");
   string tmp[]; int n = StringSplit(txt, '\n', tmp);
   if(n < 1 || StringFind(tmp[0], "HDR|v1|") != 0) { Status = "Unexpected file format"; return; }
   ArrayResize(Lines, n); for(int i = 0; i < n; i++) Lines[i] = tmp[i];
   LastOK = TimeCurrent(); Status = "OK";
}

int StartBar() { int b = BarsBack; if(b > Bars - 1) b = Bars - 1; if(b < 1) b = 1; return b; }

int LayerIndex(string l) { for(int i = 0; i < NL; i++) if(LAYER[i] == l) return i; return -1; }

datetime ServerTime(long unix)
{
   if(unix <= 0) return 0;
   long off = (long)(TimeCurrent() - TimeGMT()); off = (long)MathRound(off / 1800.0) * 1800;      // broker offset from UTC
   return (datetime)(unix + off);
}

void HLine(string name, double p, datetime t1, color c, int style, int width, string text, bool label)
{
   datetime t2 = Time[0] + PeriodSeconds() * 2;
   if(t1 >= t2) t1 = Time[StartBar()];
   ObjectCreate(0, name, OBJ_TREND, 0, t1, p, t2, p);
   ObjectSetInteger(0, name, OBJPROP_COLOR, c); ObjectSetInteger(0, name, OBJPROP_STYLE, style); ObjectSetInteger(0, name, OBJPROP_WIDTH, width);
   ObjectSetInteger(0, name, OBJPROP_RAY_RIGHT, true); ObjectSetInteger(0, name, OBJPROP_SELECTABLE, false); ObjectSetInteger(0, name, OBJPROP_BACK, true);
   ObjectSetString(0, name, OBJPROP_TOOLTIP, text + " " + DoubleToString(p, Digits));
   if(label)
   {
      string ln = name + "_T";
      ObjectCreate(0, ln, OBJ_TEXT, 0, Time[0] + PeriodSeconds() * 6, p);
      ObjectSetString(0, ln, OBJPROP_TEXT, text + " " + DoubleToString(p, Digits));
      ObjectSetInteger(0, ln, OBJPROP_COLOR, c); ObjectSetInteger(0, ln, OBJPROP_FONTSIZE, FontSize);
      ObjectSetInteger(0, ln, OBJPROP_ANCHOR, ANCHOR_LEFT_LOWER); ObjectSetInteger(0, ln, OBJPROP_SELECTABLE, false);
   }
}

void Zone(string name, double lo, double hi, color c, string text)
{
   datetime t1 = Time[StartBar()], t2 = Time[0] + PeriodSeconds() * 12;
   ObjectCreate(0, name, OBJ_RECTANGLE, 0, t1, hi, t2, lo);
   ObjectSetInteger(0, name, OBJPROP_COLOR, c); ObjectSetInteger(0, name, OBJPROP_BACK, true); ObjectSetInteger(0, name, OBJPROP_SELECTABLE, false);
   ObjectSetString(0, name, OBJPROP_TOOLTIP, text);
   string ln = name + "_T";
   ObjectCreate(0, ln, OBJ_TEXT, 0, t1, hi);
   ObjectSetString(0, ln, OBJPROP_TEXT, text); ObjectSetInteger(0, ln, OBJPROP_COLOR, clrSilver); ObjectSetInteger(0, ln, OBJPROP_FONTSIZE, FontSize - 1);
   ObjectSetInteger(0, ln, OBJPROP_ANCHOR, ANCHOR_LEFT_UPPER); ObjectSetInteger(0, ln, OBJPROP_SELECTABLE, false);
}

void PanelLine(int row, string text, color c)
{
   string n = PFX + "PNL_" + IntegerToString(row);
   ObjectCreate(0, n, OBJ_LABEL, 0, 0, 0);
   ObjectSetInteger(0, n, OBJPROP_CORNER, CORNER_LEFT_UPPER); ObjectSetInteger(0, n, OBJPROP_XDISTANCE, 8); ObjectSetInteger(0, n, OBJPROP_YDISTANCE, 62 + row * (FontSize + 7));
   ObjectSetString(0, n, OBJPROP_TEXT, text); ObjectSetInteger(0, n, OBJPROP_COLOR, c); ObjectSetInteger(0, n, OBJPROP_FONTSIZE, FontSize);
   ObjectSetString(0, n, OBJPROP_FONT, "Arial"); ObjectSetInteger(0, n, OBJPROP_SELECTABLE, false);
}

void Buttons()
{
   for(int i = 0; i < NL; i++)
   {
      string n = PFX + "BTN_" + IntegerToString(i);
      ObjectCreate(0, n, OBJ_BUTTON, 0, 0, 0);
      ObjectSetInteger(0, n, OBJPROP_CORNER, CORNER_LEFT_UPPER);
      ObjectSetInteger(0, n, OBJPROP_XDISTANCE, 8 + (i % 5) * 74); ObjectSetInteger(0, n, OBJPROP_YDISTANCE, 14 + (i / 5) * 22);
      ObjectSetInteger(0, n, OBJPROP_XSIZE, 72); ObjectSetInteger(0, n, OBJPROP_YSIZE, 20);
      ObjectSetString(0, n, OBJPROP_TEXT, LABEL[i]); ObjectSetInteger(0, n, OBJPROP_FONTSIZE, FontSize);
      ObjectSetInteger(0, n, OBJPROP_COLOR, ON[i] ? clrBlack : clrSilver);
      ObjectSetInteger(0, n, OBJPROP_BGCOLOR, ON[i] ? COL[i] : C'40,40,40');
      ObjectSetInteger(0, n, OBJPROP_STATE, false); ObjectSetInteger(0, n, OBJPROP_SELECTABLE, false);
   }
}

void Draw()
{
   ObjectsDeleteAll(0, PFX);
   Buttons();
   int row = 0, k = 0;
   for(int i = 0; i < ArraySize(Lines); i++)
   {
      string f[]; int n = StringSplit(Lines[i], '|', f);
      if(n < 2) continue;
      string kind = f[0];
      if(kind == "HDR") continue;
      int L = LayerIndex(f[1]);
      if(kind == "BIAS" || kind == "TEXT")
      {
         if(!ON[9] || n < 3) continue;
         if(f[1] == "WEIGHTY" && !ON[5]) continue;
      }
      else if(L < 0 || !ON[L]) continue;
      string nm = PFX + kind + "_" + IntegerToString(k++);
      if(kind == "LVL" && n >= 4)
         HLine(nm, StringToDouble(f[3]), Time[StartBar()], COL[L], (L == 0 ? STYLE_DASH : STYLE_DOT), 1, f[2], true);
      else if(kind == "ZONE" && n >= 6)
      {
         int d = (int)StringToInteger(f[5]);
         color zc = (L == 2) ? (d > 0 ? C'0,55,30' : C'70,20,20') : (d > 0 ? C'0,35,70' : d < 0 ? C'70,45,0' : C'45,45,45');
         Zone(nm, StringToDouble(f[3]), StringToDouble(f[4]), zc, f[2]);
      }
      else if(kind == "SETUP" && n >= 11)
      {
         int sg = (int)StringToInteger(f[3]); datetime t0 = ServerTime(StringToInteger(f[10]));
         if(t0 < Time[StartBar()] || t0 > Time[0]) t0 = Time[StartBar()];
         string side = sg > 0 ? "BUY" : "SELL";
         double e = StringToDouble(f[4]), s = StringToDouble(f[5]);
         if(e > 0) HLine(nm + "_E", e, t0, COL[L], STYLE_SOLID, 2, f[2] + " " + side + " entry · " + f[9], true);
         if(s > 0) HLine(nm + "_S", s, t0, clrRed, STYLE_DASH, 1, f[2] + " stop", true);
         for(int q = 0; q < 3; q++) { double tp = StringToDouble(f[6 + q]); if(tp > 0) HLine(nm + "_T" + IntegerToString(q), tp, t0, clrLime, STYLE_DOT, 1, f[2] + " TP" + IntegerToString(q + 1), true); }
      }
      else if(kind == "BIAS" || kind == "TEXT")
      {
         string who = f[1];
         PanelLine(row++, who + ": " + f[2], who == "WEIGHTY" ? clrMagenta : who == "ICT" ? clrDeepSkyBlue : who == "V311" ? clrMediumPurple : who == "LM" ? clrLimeGreen : clrWhite);
      }
   }
   if(ON[9])
   {
      string upd = "";
      if(ArraySize(Lines) > 0) { string h[]; if(StringSplit(Lines[0], '|', h) >= 4) upd = TimeToString(ServerTime(StringToInteger(h[3])), TIME_DATE | TIME_MINUTES) + " (server time)"; }
      PanelLine(row++, "PcJ " + Sym + " · levels updated " + upd + " · " + Status + " · drawing only, no trading", Status == "OK" ? clrSilver : clrOrange);
   }
   ChartRedraw();
}
