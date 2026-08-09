import 'dart:convert';
import 'package:http/http.dart' as http;
import 'package:shared_preferences/shared_preferences.dart';
import '../models/video.dart';
import '../models/channel.dart';

class ApiService {
  static const String _serverUrlKey = 'backend_server_url';
  
  // Default server URLs based on platform
  static String get defaultServerUrl {
    const envUrl = String.fromEnvironment('API_BASE_URL');
    if (envUrl.isNotEmpty) {
      return envUrl;
    }
    return 'https://skimtube.onrender.com';
  }


  Future<String> getServerUrl() async {
    final prefs = await SharedPreferences.getInstance();
    return prefs.getString(_serverUrlKey) ?? defaultServerUrl;
  }

  Future<void> setServerUrl(String url) async {
    final prefs = await SharedPreferences.getInstance();
    String formattedUrl = url.trim();
    if (formattedUrl.endsWith('/')) {
      formattedUrl = formattedUrl.substring(0, formattedUrl.length - 1);
    }
    await prefs.setString(_serverUrlKey, formattedUrl);
  }

  Future<bool> checkHealth() async {
    try {
      final baseUrl = await getServerUrl();
      final response = await http.get(Uri.parse('$baseUrl/api/health')).timeout(const Duration(seconds: 4));
      if (response.statusCode == 200) {
        final data = jsonDecode(response.body);
        return data['status'] == 'online';
      }
    } catch (_) {}
    return false;
  }

  Future<List<VideoModel>> getVideos({
    String? channelId,
    String? category,
    bool bookmarkedOnly = false,
    String? search,
  }) async {
    final baseUrl = await getServerUrl();
    final queryParams = <String, String>{};
    if (channelId != null && channelId.isNotEmpty) queryParams['channel_id'] = channelId;
    if (category != null && category.isNotEmpty && category != 'All') queryParams['category'] = category;
    if (bookmarkedOnly) queryParams['bookmarked_only'] = 'true';
    if (search != null && search.isNotEmpty) queryParams['search'] = search;

    try {
      final uri = Uri.parse('$baseUrl/api/videos').replace(queryParameters: queryParams);
      final response = await http.get(uri).timeout(const Duration(seconds: 8));
      if (response.statusCode == 200) {
        final List<dynamic> list = jsonDecode(response.body);
        final videos = list.map((json) => VideoModel.fromJson(json)).toList();
        if (videos.isNotEmpty) {
          return videos;
        }
      }
    } catch (_) {}

    // Smart Fallback: If remote host (e.g. cloud) is empty or unreachable, try local backend server
    if (!baseUrl.contains('127.0.0.1') && !baseUrl.contains('localhost')) {
      try {
        final localUri = Uri.parse('http://127.0.0.1:8000/api/videos').replace(queryParameters: queryParams);
        final response = await http.get(localUri).timeout(const Duration(seconds: 4));
        if (response.statusCode == 200) {
          final List<dynamic> list = jsonDecode(response.body);
          return list.map((json) => VideoModel.fromJson(json)).toList();
        }
      } catch (_) {}
    }

    return [];
  }

  Future<VideoModel> getVideoDetail(String videoId) async {
    final baseUrl = await getServerUrl();
    final uri = Uri.parse('$baseUrl/api/videos/$videoId');
    final response = await http.get(uri).timeout(const Duration(seconds: 10));

    if (response.statusCode == 200) {
      return VideoModel.fromJson(jsonDecode(response.body));
    } else {
      throw Exception('Failed to fetch video details: ${response.statusCode}');
    }
  }

  Future<bool> toggleBookmark(String videoId) async {
    final baseUrl = await getServerUrl();
    final uri = Uri.parse('$baseUrl/api/videos/$videoId/bookmark');
    final response = await http.post(uri).timeout(const Duration(seconds: 5));

    if (response.statusCode == 200) {
      final data = jsonDecode(response.body);
      return data['is_bookmarked'] ?? false;
    }
    return false;
  }

  static const String _channelsKey = 'local_channels_json';

  Future<List<ChannelModel>> getLocalChannels() async {
    final prefs = await SharedPreferences.getInstance();
    final jsonStr = prefs.getString(_channelsKey);
    if (jsonStr == null || jsonStr.isEmpty) {
      return [];
    }
    try {
      final List<dynamic> list = jsonDecode(jsonStr);
      return list.map((json) => ChannelModel.fromJson(json)).toList();
    } catch (_) {
      return [];
    }
  }

  Future<void> saveLocalChannels(List<ChannelModel> channels) async {
    final prefs = await SharedPreferences.getInstance();
    final jsonStr = jsonEncode(channels.map((c) => {
      'channel_id': c.channelId,
      'name': c.name,
    }).toList());
    await prefs.setString(_channelsKey, jsonStr);
  }

  Future<List<ChannelModel>> getChannels() async {
    try {
      final baseUrl = await getServerUrl();
      final uri = Uri.parse('$baseUrl/api/channels');
      final response = await http.get(uri).timeout(const Duration(seconds: 5));
      if (response.statusCode == 200) {
        final List<dynamic> list = jsonDecode(response.body);
        final serverChannels = list.map((json) => ChannelModel.fromJson(json)).toList();
        
        final local = await getLocalChannels();
        bool modified = false;
        for (final sc in serverChannels) {
          if (!local.any((lc) => lc.channelId == sc.channelId)) {
            local.add(sc);
            modified = true;
          }
        }
        if (modified) {
          await saveLocalChannels(local);
        }
        return local;
      }
    } catch (_) {}
    return getLocalChannels();
  }

  Future<ChannelModel> addChannel(String channelId, String name) async {
    final local = await getLocalChannels();
    final existingLocal = local.firstWhere(
      (c) => c.channelId == channelId || c.name.toLowerCase() == name.toLowerCase(),
      orElse: () => ChannelModel(id: 0, channelId: '', name: '', createdAt: ''),
    );

    if (existingLocal.channelId.isNotEmpty) {
      return existingLocal;
    }

    final baseUrl = await getServerUrl();
    final uri = Uri.parse('$baseUrl/api/channels');

    try {
      final response = await http.post(
        uri,
        headers: {'Content-Type': 'application/json'},
        body: jsonEncode({'channel_id': channelId, 'name': name}),
      ).timeout(const Duration(seconds: 15));

      if (response.statusCode == 200 || response.statusCode == 201) {
        final resolvedChannel = ChannelModel.fromJson(jsonDecode(response.body));
        if (!local.any((c) => c.channelId == resolvedChannel.channelId)) {
          local.add(resolvedChannel);
          await saveLocalChannels(local);
        }
        return resolvedChannel;
      } else {
        final data = jsonDecode(response.body);
        final detail = (data['detail'] ?? data['error'] ?? data['message'] ?? '').toString();
        if (detail.toLowerCase().contains('already exist')) {
          final newCh = ChannelModel(
            id: DateTime.now().millisecondsSinceEpoch,
            channelId: channelId,
            name: name,
            createdAt: DateTime.now().toIso8601String(),
          );
          if (!local.any((c) => c.channelId == channelId)) {
            local.add(newCh);
            await saveLocalChannels(local);
          }
          return newCh;
        }
        throw Exception(detail.isNotEmpty ? detail : 'Failed to add channel');
      }
    } catch (e) {
      if (e.toString().toLowerCase().contains('already exist')) {
        final newCh = ChannelModel(
          id: DateTime.now().millisecondsSinceEpoch,
          channelId: channelId,
          name: name,
          createdAt: DateTime.now().toIso8601String(),
        );
        if (!local.any((c) => c.channelId == channelId)) {
          local.add(newCh);
          await saveLocalChannels(local);
        }
        return newCh;
      }
      // If network exception occurs, save channel locally to prevent blocking user
      final newCh = ChannelModel(
        id: DateTime.now().millisecondsSinceEpoch,
        channelId: channelId,
        name: name,
        createdAt: DateTime.now().toIso8601String(),
      );
      if (!local.any((c) => c.channelId == channelId)) {
        local.add(newCh);
        await saveLocalChannels(local);
      }
      return newCh;
    }
  }

  Future<void> deleteChannel(String channelId) async {
    final local = await getLocalChannels();
    local.removeWhere((c) => c.channelId == channelId);
    await saveLocalChannels(local);

    try {
      final baseUrl = await getServerUrl();
      final uri = Uri.parse('$baseUrl/api/channels/$channelId');
      await http.delete(uri).timeout(const Duration(seconds: 5));
    } catch (_) {}
  }

  Future<void> triggerSync() async {
    final local = await getLocalChannels();
    final baseUrl = await getServerUrl();
    
    for (final ch in local) {
      try {
        final uri = Uri.parse('$baseUrl/api/channels');
        await http.post(
          uri,
          headers: {'Content-Type': 'application/json'},
          body: jsonEncode({'channel_id': ch.channelId, 'name': ch.name}),
        ).timeout(const Duration(seconds: 5));
      } catch (_) {}
    }

    final uri = Uri.parse('$baseUrl/api/sync');
    await http.post(uri).timeout(const Duration(seconds: 5));
  }

  Future<bool> checkSyncStatus() async {
    try {
      final baseUrl = await getServerUrl();
      final uri = Uri.parse('$baseUrl/api/sync/status');
      final response = await http.get(uri).timeout(const Duration(seconds: 4));
      if (response.statusCode == 200) {
        final data = jsonDecode(response.body);
        return data['is_syncing'] ?? false;
      }
    } catch (_) {}
    return false;
  }

  Future<Map<String, dynamic>> getSchedule() async {
    final baseUrl = await getServerUrl();
    final uri = Uri.parse('$baseUrl/api/schedule');
    final response = await http.get(uri).timeout(const Duration(seconds: 5));
    if (response.statusCode == 200) {
      return jsonDecode(response.body) as Map<String, dynamic>;
    }
    throw Exception('Failed to get schedule');
  }

  Future<void> updateSchedule({required bool enabled, required int hour, required int minute}) async {
    final baseUrl = await getServerUrl();
    final uri = Uri.parse('$baseUrl/api/schedule');
    final response = await http.post(
      uri,
      headers: {'Content-Type': 'application/json'},
      body: jsonEncode({
        'enabled': enabled,
        'hour': hour,
        'minute': minute,
      }),
    ).timeout(const Duration(seconds: 5));
    if (response.statusCode != 200) {
      throw Exception('Failed to update schedule');
    }
  }
}
