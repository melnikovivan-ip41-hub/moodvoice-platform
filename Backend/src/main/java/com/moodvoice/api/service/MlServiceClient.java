package com.moodvoice.api.service;

import tools.jackson.databind.ObjectMapper;
import com.moodvoice.api.dto.MlAnalysisResponse;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.core.io.ByteArrayResource;
import org.springframework.http.MediaType;
import org.springframework.http.client.SimpleClientHttpRequestFactory;
import org.springframework.stereotype.Service;
import org.springframework.util.LinkedMultiValueMap;
import org.springframework.util.MultiValueMap;
import org.springframework.web.client.RestClient;

import java.nio.charset.StandardCharsets;

@Service
public class MlServiceClient {

    private final RestClient restClient;
    private final ObjectMapper objectMapper;

    public MlServiceClient(@Value("${ml.service.url:http://localhost:8000}") String mlServiceUrl,
                           ObjectMapper objectMapper) {
        SimpleClientHttpRequestFactory factory = new SimpleClientHttpRequestFactory();
        factory.setConnectTimeout(10000);
        factory.setReadTimeout(600000);

        this.restClient = RestClient.builder()
                .requestFactory(factory)
                .baseUrl(mlServiceUrl)
                .build();
        this.objectMapper = objectMapper;
    }

    public MlAnalysisResponse analyzeAudio(byte[] audioBytes, String originalFilename) {
        String safeFilename = (originalFilename != null && !originalFilename.isBlank())
                ? originalFilename
                : "recording.webm";

        ByteArrayResource fileResource = new ByteArrayResource(audioBytes) {
            @Override
            public String getFilename() {
                return safeFilename;
            }
        };

        MultiValueMap<String, Object> body = new LinkedMultiValueMap<>();
        body.add("file", fileResource);

        try {
            byte[] rawBytes = restClient.post()
                    .uri("/analyze")
                    .contentType(MediaType.MULTIPART_FORM_DATA)
                    .accept(MediaType.APPLICATION_JSON)
                    .body(body)
                    .retrieve()
                    .body(byte[].class);

            if (rawBytes == null || rawBytes.length == 0) {
                throw new RuntimeException("ML-сервіс повернув порожнє тіло відповіді");
            }

            String rawResponse = new String(rawBytes, StandardCharsets.UTF_8);
            return objectMapper.readValue(rawResponse, MlAnalysisResponse.class);
        } catch (Exception e) {
            e.printStackTrace();
            throw new RuntimeException("Помилка виклику/парсингу ML-сервісу: " + e.getMessage(), e);
        }
    }
}
