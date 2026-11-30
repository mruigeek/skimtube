import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:http/http.dart' as http;
import 'package:shared_preferences/shared_preferences.dart';

import '../models/channel.dart';
import '../models/video.dart';

/// An error with a message that is safe to show to users.
class ApiException implements Exception {
  final String message;
  final bool isNetworkError;

  const ApiException(this.message, {this.isNetworkError = false});

  @override
  String toString() => message;
}

/// Adds the private server's access key (`--dart-define=APP_ACCESS_KEY=...`) to every request.
class _AppKeyClient extends http.BaseClient {
  _AppKeyClient(this._inner, this._key);

  final http.Client _inner;
  final String _key;

  @override
  Future<http.StreamedResponse> send(http.BaseRequest request) {
    if (_key.isNotEmpty) request.headers['X-App-Key'] = _key;
    return _inner.send(request);
  }
}

class ApiService {
  ApiService({http.Client? client, String appKey = const String.fromEnvironment('APP_ACCESS_KEY')})
      : _client = _AppKeyClient(client ?? http.Client(), appKey);

  final http.Client _client;

  static const String _serverUrlKey = 'backend_server_url';
  static const String _channelsKey = 'local_channels_json';
  static const String _bookmarksKey = 'local_bookmarks_json';
  static const int maxChannels = 50;

  static const String _offlineMessage = "You're offline or the server can't be reached. Check your connection and try again.";

  static String get defaultServerUrl {
    const envUrl = String.fromEnvironment('API_BASE_URL');
    return envUrl.isNotEmpty ? envUrl : 'https://skimtube.onrender.com';
  }

  Future<String> getServerUrl() async {
    final prefs = await SharedPreferences.getInstance();
    return prefs.getString(_serverUrlKey) ?? defaultServerUrl;
  }

  Future<void> setServerUrl(String url) async {
    final prefs = await SharedPreferences.getInstance();
    var formatted = url.trim();
    while (formatted.endsWith('/')) {
      formatted = formatted.substring(0, formatted.length - 1);
    }
    await prefs.setString(_serverUrlKey, formatted);
  }

  Future<http.Response> _send(Future<http.Response> Function(String baseUrl) request) async {
    final baseUrl = await getServerUrl();
    try {
      return await request(baseUrl);
    } on TimeoutException {
      throw const ApiException('The server is taking too long to respond. It may be waking up — try again in a moment.',
          isNetworkError: true);
    } on SocketException {
      throw const ApiException(_offlineMessage, isNetworkError: true);
    } on http.ClientException {
      throw const ApiException(_offlineMessage, isNetworkError: true);
    }
  }

  ApiException _errorFrom(http.Response response, String fallback) {
    if (response.statusCode == 429) {
      return const ApiException("You're doing that too often. Please wait a bit and try again.");
    }
    if (response.statusCode >= 500) {
      return const ApiException('The server ran into a problem. Please try again later.');
    }
    try {
      final data = jsonDecode(response.body);
      final detail = data is Map ? data['detail'] : null;
      if (detail is String && detail.isNotEmpty && detail.length < 200) {
        return ApiException(detail);
      }
    } catch (_) {}
    return ApiException(fallback);
  }

  Future<bool> checkHealth() async => (await getServerInfo())?['status'] == 'online';

  /// The server's health payload (includes `contact_email` for creator requests), or null.
  Future<Map<String, dynamic>?> getServerInfo() async {
    try {
      final response = await _send((base) => _client.get(Uri.parse('$base/api/health')).timeout(const Duration(seconds: 6)));
      if (response.statusCode == 200) {
        final data = jsonDecode(response.body);
        if (data is Map<String, dynamic>) return data;
      }
    } catch (_) {}
    return null;
  }

  /// Asks the server to summarize a pending video from captions this device
  /// fetched. Without [transcript] the server uses the public description.
  /// Returns null when another device is already summarizing it.
  Future<VideoModel?> summarizeVideo(String videoId, {String? transcript}) async {
    final response = await _send((base) => _client
        .post(
          Uri.parse('$base/api/videos/${Uri.encodeComponent(videoId)}/summary'),
          headers: {'Content-Type': 'application/json'},
          body: jsonEncode({if (transcript != null) 'transcript': transcript}),
        )
        .timeout(const Duration(seconds: 120)));
    if (response.statusCode == 409) return null;
    if (response.statusCode != 200) {
      throw _errorFrom(response, "Couldn't summarize this video.");
    }
    return VideoModel.fromJson(jsonDecode(response.body));
  }

  Future<List<VideoModel>> getVideos({
    required List<String> channelIds,
    String? category,
    String? search,
  }) async {
    if (channelIds.isEmpty) return [];
    final queryParams = <String, String>{'channel_ids': channelIds.take(maxChannels).join(',')};
    if (category != null && category.isNotEmpty && category != 'All') queryParams['category'] = category;
    if (search != null && search.isNotEmpty) queryParams['search'] = search;

    final response = await _send((base) => _client
        .get(Uri.parse('$base/api/videos').replace(queryParameters: queryParams))
        .timeout(const Duration(seconds: 30)));
    if (response.statusCode != 200) {
      throw _errorFrom(response, "Couldn't load your feed.");
    }
    final List<dynamic> list = jsonDecode(response.body);
    return list.map((json) => VideoModel.fromJson(json as Map<String, dynamic>)).toList();
  }

  Future<VideoModel> getVideoDetail(String videoId) async {
    final response = await _send((base) => _client
        .get(Uri.parse('$base/api/videos/${Uri.encodeComponent(videoId)}'))
        .timeout(const Duration(seconds: 15)));
    if (response.statusCode != 200) {
      throw _errorFrom(response, "Couldn't load the full digest.");
    }
    return VideoModel.fromJson(jsonDecode(response.body));
  }

  // ── Channels (stored on-device; the server only knows channel IDs) ─────────

  Future<List<ChannelModel>> getLocalChannels() async {
    final prefs = await SharedPreferences.getInstance();
    final jsonStr = prefs.getString(_channelsKey);
    if (jsonStr == null || jsonStr.isEmpty) return [];
    try {
      final List<dynamic> list = jsonDecode(jsonStr);
      return list.map((json) => ChannelModel.fromJson(json)).where((c) => c.channelId.isNotEmpty).toList();
    } catch (_) {
      return [];
    }
  }

  Future<void> saveLocalChannels(List<ChannelModel> channels) async {
    final prefs = await SharedPreferences.getInstance();
    await prefs.setString(_channelsKey, jsonEncode(channels.map((c) => c.toJson()).toList()));
  }

  /// Resolves a handle, URL or channel ID on the server and saves it on this device.
  Future<ChannelModel> addChannel(String input) async {
    final value = input.trim();
    if (value.isEmpty) {
      throw const ApiException('Enter a YouTube channel @handle, URL or channel ID.');
    }
    final local = await getLocalChannels();
    if (local.length >= maxChannels) {
      throw const ApiException('You can follow up to $maxChannels channels. Remove one to add another.');
    }

    final response = await _send((base) => _client
        .post(
          Uri.parse('$base/api/channels'),
          headers: {'Content-Type': 'application/json'},
          body: jsonEncode({'channel_id': value}),
        )
        .timeout(const Duration(seconds: 45)));
    if (response.statusCode != 200 && response.statusCode != 201) {
      throw _errorFrom(response, "Couldn't add that channel.");
    }

    final channel = ChannelModel.fromJson(jsonDecode(response.body));
    if (local.any((c) => c.channelId == channel.channelId)) {
      throw ApiException('You already follow ${channel.name}.');
    }
    local.add(channel);
    await saveLocalChannels(local);
    return channel;
  }

  Future<int> removeChannel(String channelId) async {
    final local = await getLocalChannels();
    final index = local.indexWhere((c) => c.channelId == channelId);
    if (index >= 0) {
      local.removeAt(index);
      await saveLocalChannels(local);
    }
    return index;
  }

  Future<void> restoreChannel(ChannelModel channel, int index) async {
    final local = await getLocalChannels();
    if (local.any((c) => c.channelId == channel.channelId)) return;
    local.insert(index.clamp(0, local.length), channel);
    await saveLocalChannels(local);
  }

  // ── Sync ──────────────────────────────────────────────────────────────────

  /// Returns true if a new sync started, false if one was already running.
  Future<bool> triggerSync(List<String> channelIds) async {
    if (channelIds.isEmpty) return false;
    final response = await _send((base) => _client
        .post(
          Uri.parse('$base/api/sync'),
          headers: {'Content-Type': 'application/json'},
          body: jsonEncode({'channel_ids': channelIds.take(maxChannels).toList()}),
        )
        .timeout(const Duration(seconds: 45)));
    if (response.statusCode != 200) {
      throw _errorFrom(response, "Couldn't start a sync.");
    }
    return jsonDecode(response.body)['status'] == 'sync_started';
  }

  Future<bool> checkSyncStatus() async {
    try {
      final response = await _send(
          (base) => _client.get(Uri.parse('$base/api/sync/status')).timeout(const Duration(seconds: 8)));
      if (response.statusCode == 200) {
        return jsonDecode(response.body)['is_syncing'] ?? false;
      }
    } catch (_) {}
    return false;
  }

  // ── Bookmarks (full copies stored on-device so they survive server cleanup) ─

  Future<List<VideoModel>> getBookmarks() async {
    final prefs = await SharedPreferences.getInstance();
    final jsonStr = prefs.getString(_bookmarksKey);
    if (jsonStr == null || jsonStr.isEmpty) return [];
    try {
      final List<dynamic> list = jsonDecode(jsonStr);
      return list.map((json) => VideoModel.fromJson(json)..isBookmarked = true).toList();
    } catch (_) {
      return [];
    }
  }

  Future<void> saveBookmarks(List<VideoModel> bookmarks) async {
    final prefs = await SharedPreferences.getInstance();
    await prefs.setString(_bookmarksKey, jsonEncode(bookmarks.map((v) => v.toJson()).toList()));
  }
}
