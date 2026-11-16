import 'dart:async';
import 'dart:convert';
import 'package:http/http.dart' as http;
import 'package:shared_preferences/shared_preferences.dart';

class WoodsApi {
  static final Map<String,Map<String,dynamic>> _getCache={};
  static final Map<String,DateTime> _getCacheAt={};
  static const base='https://woodsclub-ugtl.onrender.com/api/v1/mobile';
  Future<String?> token() async=>(await SharedPreferences.getInstance()).getString('session_token');
  Future<void> saveToken(String v) async{
    await (await SharedPreferences.getInstance()).setString('session_token',v);
    _getCache.clear();_getCacheAt.clear();
  }
  Future<void> clearToken() async{
    await (await SharedPreferences.getInstance()).remove('session_token');
    _getCache.clear();_getCacheAt.clear();
  }

  Future<Map<String,dynamic>> _request(String path,{String method='GET',Map<String,dynamic>? body}) async{
    final t=await token();final h=<String,String>{'Content-Type':'application/json'};if(t!=null)h['Authorization']='Bearer $t';
    if(method=='GET'){
      final cached=_getCache[path],at=_getCacheAt[path];
      if(cached!=null&&at!=null&&DateTime.now().difference(at)<const Duration(seconds:20))return Map<String,dynamic>.from(cached);
    }
    final u=Uri.parse('$base$path');late http.Response r;
    try{
      if(method=='PUT')r=await http.put(u,headers:h,body:jsonEncode(body??{})).timeout(const Duration(seconds:25));
      else if(method=='POST')r=await http.post(u,headers:h,body:jsonEncode(body??{})).timeout(const Duration(seconds:25));
      else if(method=='DELETE')r=await http.delete(u,headers:h,body:jsonEncode(body??{})).timeout(const Duration(seconds:25));
      else r=await http.get(u,headers:h).timeout(const Duration(seconds:25));
    }on TimeoutException{
      throw Exception('WoodsClub is taking too long to respond. Please check your connection and try again.');
    }
    Map<String,dynamic> d;
    try {
      final decoded=r.body.isEmpty?<String,dynamic>{}:jsonDecode(r.body);
      d=decoded is Map ? Map<String,dynamic>.from(decoded) : <String,dynamic>{};
    } catch (_) {
      final body=r.body.trim();
      final detail=body.replaceAll(RegExp(r'<[^>]*>'),' ').replaceAll(RegExp(r'\s+'),' ').trim();
      throw Exception(r.statusCode>=400
        ? 'WoodsClub server returned HTTP ${r.statusCode}. Please update the WoodsClub website service and try again.'
        : 'WoodsClub server returned an invalid response${detail.isEmpty ? '.' : ': $detail'}');
    }
    if(r.statusCode>=400)throw Exception(d['error']??'WoodsClub API request failed (HTTP ${r.statusCode}).');
    if(method=='GET'){
      _getCache[path]=Map<String,dynamic>.from(d);
      _getCacheAt[path]=DateTime.now();
    }else{
      _getCache.clear();
      _getCacheAt.clear();
    }
    return d;
  }
  Future<String> loginUrl()async{final r=await http.get(Uri.parse('$base/auth/start'));final d=jsonDecode(r.body)as Map<String,dynamic>;if(r.statusCode>=400)throw Exception(d['error']??'Could not start Discord sign-in.');return d['authorization_url']as String;}
  Future<Map<String,dynamic>> exchange(String code)async{final r=await http.post(Uri.parse('$base/auth/exchange'),headers:{'Content-Type':'application/json'},body:jsonEncode({'code':code}));final d=jsonDecode(r.body)as Map<String,dynamic>;if(r.statusCode>=400)throw Exception(d['error']??'Could not complete sign-in.');await saveToken(d['token']as String);return d;}
  Future<Map<String,dynamic>> me()=>_request('/me');
  Future<Map<String,dynamic>> admin()=>_request('/admin');
  Future<Map<String,dynamic>> theme()=>_request('/theme');
  Future<Map<String,dynamic>> adminSetTheme(String theme)=>_request('/admin/theme',method:'POST',body:{'theme':theme});
  Future<Map<String,dynamic>> adminSendNotification(String audience,String title,String message,{String actionUrl=''})=>_request('/admin/notifications',method:'POST',body:{'audience':audience,'title':title,'message':message,'action_url':actionUrl});
  Future<Map<String,dynamic>> adminShopCreate(String name,String description,int price,int stock,String category,int foodRestore)=>_request('/admin/shop',method:'POST',body:{'name':name,'description':description,'price':price,'stock':stock,'category':category,'food_restore':foodRestore});
  Future<Map<String,dynamic>> adminShopEdit(int id,String name,String description,int price,int stock,String category,int foodRestore)=>_request('/admin/shop/$id',method:'PUT',body:{'name':name,'description':description,'price':price,'stock':stock,'category':category,'food_restore':foodRestore});
  Future<void> adminShopDelete(int id)async{await _request('/admin/shop/$id',method:'DELETE');}
  Future<Map<String,dynamic>> adminGrantPremium(String userId,int days)=>_request('/admin/premium',method:'POST',body:{'user_id':userId,'days':days});
  Future<Map<String,dynamic>> servers()=>_request('/servers');
  Future<Map<String,dynamic>> server(int id)=>_request('/servers/$id');
  Future<Map<String,dynamic>> members(int id)=>_request('/servers/$id/members');
  Future<Map<String,dynamic>> action(int id,Map<String,dynamic> body)=>_request('/servers/$id/actions',method:'POST',body:body);
  Future<Map<String,dynamic>> feature(int id,String f)=>_request('/servers/$id/features/$f');
  Future<Map<String,dynamic>> saveFeature(int id,String f,Map<String,dynamic> body)=>_request('/servers/$id/features/$f',method:'PUT',body:body);
  Future<Map<String,dynamic>> leaderboard()=>_request('/leaderboard');
  Future<Map<String,dynamic>> bankHistory()=>_request('/bank/history');
  Future<Map<String,dynamic>> shop()=>_request('/shop');
  Future<Map<String,dynamic>> inventory()=>_request('/inventory');
  Future<Map<String,dynamic>> economyAction(Map<String,dynamic> body)=>_request('/economy/action',method:'POST',body:body);
  Future<Map<String,dynamic>> notifications()=>_request('/notifications');
  Future<void> readNotification(int id)async{await _request('/notifications/$id/read',method:'POST');}
  Future<void> readAll()async{await _request('/notifications/read-all',method:'POST');}
  Future<void> registerDevice(String token,String version)async{await _request('/device',method:'POST',body:{'fcm_token':token,'platform':'android','app_version':version});}
  Future<void> logout()async{try{await _request('/auth/logout',method:'POST');}finally{await clearToken();}}
}