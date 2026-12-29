//+------------------------------------------------------------------+
//|                                                MT5_AI_Bridge.mq5 |
//|     Opsional: Bridge EA untuk VPS Windows / MT5 Desktop          |
//|     (Otomatis tersinkron ke aplikasi MT5 di HP Android Anda)     |
//+------------------------------------------------------------------+
#property copyright "MT5 Android AI Agent"
#property version   "1.00"
#property strict

#include <Trade/Trade.mqh>

input string InpServerUrl   = "http://127.0.0.1:8080"; // URL server Python AI Agent
input int    InpPollSeconds = 10;                      // Interval cek sinyal (detik)
input bool   InpAllowLive   = false;                   // Wajib FALSE untuk keamanan (Demo saja)
input ulong  InpMagicNumber = 20261227;                // Magic number EA

CTrade trade;
int    lastSignalId = -1;

string ExtractJsonString(const string json, const string key)
{
   string token = "\"" + key + "\":";
   int pos = StringFind(json, token);
   if(pos < 0) return "";
   pos += StringLen(token);
   while(pos < StringLen(json) && (StringGetCharacter(json, pos) == ' ' || StringGetCharacter(json, pos) == '\t'))
      pos++;
   if(StringGetCharacter(json, pos) != '"') return "";
   pos++;
   int endPos = StringFind(json, "\"", pos);
   if(endPos < 0) return "";
   return StringSubstr(json, pos, endPos - pos);
}

double ExtractJsonNumber(const string json, const string key)
{
   string token = "\"" + key + "\":";
   int pos = StringFind(json, token);
   if(pos < 0) return 0.0;
   pos += StringLen(token);
   while(pos < StringLen(json) && (StringGetCharacter(json, pos) == ' ' || StringGetCharacter(json, pos) == '\t'))
      pos++;
   int endPos = pos;
   while(endPos < StringLen(json))
   {
      ushort ch = StringGetCharacter(json, endPos);
      if((ch >= '0' && ch <= '9') || ch == '.' || ch == '-') endPos++;
      else break;
   }
   return StringToDouble(StringSubstr(json, pos, endPos - pos));
}

int OnInit()
{
   if(!InpAllowLive && AccountInfoInteger(ACCOUNT_TRADE_MODE) == ACCOUNT_TRADE_MODE_REAL)
   {
      Print("DIBLOKIR: Akun REAL terdeteksi sementara InpAllowLive=false.");
      return INIT_FAILED;
   }
   trade.SetExpertMagicNumber(InpMagicNumber);
   EventSetTimer(InpPollSeconds);
   Print("MT5_AI_Bridge aktif. Tambahkan URL di Tools > Options > Expert Advisors > Allow WebRequest: ", InpServerUrl);
   return INIT_SUCCEEDED;
}

void OnDeinit(const int reason)
{
   EventKillTimer();
}

void AckSignal(int sigId)
{
   char post[], result[];
   string headers = "Content-Type: application/json\r\n";
   string body = "{\"signal_id\":" + IntegerToString(sigId) + "}";
   StringToCharArray(body, post, 0, StringLen(body));
   string resHeaders;
   WebRequest("POST", InpServerUrl + "/api/mql5/ack", headers, 5000, post, result, resHeaders);
}

void OnTimer()
{
   char post[], result[];
   string resHeaders;
   int status = WebRequest("GET", InpServerUrl + "/api/mql5/latest-signal", "", 5000, post, result, resHeaders);
   if(status != 200) return;

   string body = CharArrayToString(result);
   if(StringFind(body, "\"has_signal\":true") < 0 && StringFind(body, "\"has_signal\": true") < 0)
      return;

   int sigId     = (int)ExtractJsonNumber(body, "id");
   string action = ExtractJsonString(body, "action");
   string symbol = ExtractJsonString(body, "symbol");
   double lot    = ExtractJsonNumber(body, "suggested_lot");
   double sl     = NormalizeDouble(ExtractJsonNumber(body, "stop_loss"), (int)SymbolInfoInteger(symbol, SYMBOL_DIGITS));
   double tp     = NormalizeDouble(ExtractJsonNumber(body, "take_profit"), (int)SymbolInfoInteger(symbol, SYMBOL_DIGITS));

   if(sigId <= 0 || sigId == lastSignalId || lot <= 0 || sl <= 0 || tp <= 0)
      return;

   bool ok = false;
   if(action == "BUY")
      ok = trade.Buy(lot, symbol, 0.0, sl, tp, "AI-Agent#" + IntegerToString(sigId));
   else if(action == "SELL")
      ok = trade.Sell(lot, symbol, 0.0, sl, tp, "AI-Agent#" + IntegerToString(sigId));

   if(ok)
   {
      lastSignalId = sigId;
      AckSignal(sigId);
      Print("Eksekusi berhasil sinyal #", sigId, " ", action, " ", lot, " ", symbol);
   }
   else
   {
      Print("Eksekusi gagal sinyal #", sigId, " retcode=", trade.ResultRetcode());
   }
}
//+------------------------------------------------------------------+
