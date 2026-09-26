import 'dart:convert';
import 'package:http/http.dart' as http;
import 'package:shared_preferences/shared_preferences.dart';

class WoodsApi {
  static const base = 'https://woodsclub.onrender.com/api/v1/mobile';

  Future<String?> token() async => (await SharedPreferences.getInstance()).getString('session_token');
  Future<void> saveToken(String value) async => (await SharedPreferences.getInstance()).setString('session_token', value);
  Future<void> clearToken() async => (await SharedPreferences.getInstance()).remove('session_token');

  Future<Map<String, dynamic>> _request(String path, {String method='GET', Map<String,dynamic>? body}) async {
    final t = await token();
    final headers = <String,String>{'Content-Type':'application/json'};
    if (t != null) headers['Authorization'] = 'Bearer $t';
    final uri = Uri.parse('$base$path');
    final response = method == 'POST'
      ? await http.post(uri, headers: headers, body: jsonEncode(body ?? {}))
      : method == 'DELETE'
        ? await http.delete(uri, headers: headers, body: jsonEncode(body ?? {}))
        : await http.get(uri, headers: headers);
    final data = response.body.isEmpty ? <String,dynamic>{} : jsonDecode(response.body) as Map<String,dynamic>;
    if (response.statusCode >= 400) throw Exception(data['error'] ?? 'WoodsClub API request failed.');
    return data;
  }

  Future<String> loginUrl() async {
    final response = await http.get(Uri.parse('$base/auth/start'));
    final data = jsonDecode(response.body) as Map<String,dynamic>;
    if (response.statusCode >= 400) throw Exception(data['error'] ?? 'Could not start Discord sign-in.');
    return data['authorization_url'] as String;
  }

  Future<Map<String,dynamic>> exchange(String code) async {
    final response = await http.post(Uri.parse('$base/auth/exchange'),
      headers: {'Content-Type':'application/json'}, body: jsonEncode({'code':code}));
    final data = jsonDecode(response.body) as Map<String,dynamic>;
    if (response.statusCode >= 400) throw Exception(data['error'] ?? 'Could not complete sign-in.');
    await saveToken(data['token'] as String);
    return data;
  }

  Future<Map<String,dynamic>> me() => _request('/me');
  Future<Map<String,dynamic>> notifications() => _request('/notifications');
  Future<void> readNotification(int id) async { await _request('/notifications/$id/read', method:'POST'); }
  Future<void> readAll() async { await _request('/notifications/read-all', method:'POST'); }
  Future<void> registerDevice(String fcmToken, String version) async {
    await _request('/device', method:'POST', body:{'fcm_token':fcmToken,'platform':'android','app_version':version});
  }
  Future<void> logout() async { try { await _request('/auth/logout', method:'POST'); } finally { await clearToken(); } }
}
